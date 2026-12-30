"""Acceptance checks for an installed V1.4.0 full-universe release."""
import itertools
import json
import unittest

import duckdb
import numpy as np
import pandas as pd

from v14.validate import CONDITIONS, DAYS, END, FWD, MONTHS, P, holm, ms


def metadata(directory, filename="summary.json"):
    return json.loads((directory / filename).read_text())


def csv(directory, name):
    return pd.read_csv(directory / (name + ".csv"))


UNIVERSE = metadata(P, "universe.json")
FULL = set(UNIVERSE["full"])
PANEL = set(UNIVERSE["panel"])
COHORTS = {"full": FULL, "rest": FULL - PANEL}
SPLITS = ("explore", "check", "forward")
HORIZONS = (15, 60)
ENDPOINTS = ("range_pct", "signed_ret")


class FullReleaseTests(unittest.TestCase):
    def test_archive_checksums(self):
        def audit(frame):
            return frame.set_index(["symbol", "period"])[["status", "sha256"]].sort_index()

        full = audit(csv(P / "full", "coverage"))
        self.assertTrue(full.index.is_unique)
        expected = itertools.product(FULL, MONTHS + DAYS)
        self.assertEqual(set(full.index), set(expected))
        self.assertTrue(full.status.isin(["absent", "verified"]).all())
        self.assertTrue(full.loc[full.status == "verified", "sha256"].str.fullmatch("[0-9a-f]{64}").fillna(False).all())
        hist = csv(P.parent / "v13/full_results", "coverage").rename(columns={"month": "period"})
        refs = [audit(hist[hist.symbol.isin(FULL)]), audit(csv(P / "results", "coverage"))]
        for reference in refs:
            pd.testing.assert_frame_equal(full.loc[reference.index], reference)
        rest = audit(csv(P / "rest", "coverage"))
        pd.testing.assert_frame_equal(rest, full[~full.index.get_level_values("symbol").isin(PANEL)])

    def test_counts_and_families(self):
        for cohort, symbols in COHORTS.items():
            directory = P / cohort
            with self.subTest(cohort=cohort):
                self.assertEqual(set(metadata(directory)["requested_symbols"]), symbols)
                counts = csv(directory, "counts").set_index(["split", "horizon"])
                self.assertCountEqual(counts.index, itertools.product(SPLITS, HORIZONS))
                self.assertTrue(counts.symbols.between(1, len(symbols)).all())
                cond = csv(directory, "conditional").set_index(["split", "horizon", "condition"])
                self.assertCountEqual(cond.index, itertools.product(SPLITS, HORIZONS, ["Baseline", *CONDITIONS]))
                baseline = cond.xs("Baseline", level="condition").n.sort_index()
                pd.testing.assert_series_equal(counts.n.sort_index(), baseline)
                matched = csv(directory, "matched")
                self.assertCountEqual(matched.set_index(["split", "horizon", "condition", "endpoint"]).index,
                                      itertools.product(SPLITS, HORIZONS, CONDITIONS, ENDPOINTS))
                self.assertTrue((matched.n_matched <= matched.n_treated).all())
                np.testing.assert_allclose(matched.coverage, matched.n_matched / matched.n_treated)
                for _, family in matched.groupby("split"):
                    np.testing.assert_allclose(family.p_holm, holm(family.p_boot))
                self.assertTrue(set(csv(directory, "assets").symbol) <= symbols)

    def test_frozen_models(self):
        full = P / "full"
        models = metadata(full, "frozen_models.json")
        keys = [(m["horizon"], m["model"]) for m in models]
        self.assertCountEqual(keys, itertools.product(HORIZONS, ["price_vol", "plus_flow", "plus_context"]))
        rest_models = P / "rest/frozen_models.json"
        if rest_models.exists():
            self.assertEqual(models, json.loads(rest_models.read_text()))
        for cohort in COHORTS:
            scores = csv(P / cohort, "incremental").set_index(["horizon", "model"])
            self.assertCountEqual(scores.reset_index().set_index(["horizon", "model", "split", "endpoint"]).index,
                                  [(*key, split, ep) for key in keys for split in ("check", "forward") for ep in ENDPOINTS])
            for model in models:
                rows = scores.loc[[(model["horizon"], model["model"])]]
                self.assertTrue((rows.n_train == model["n_train"]).all())

    def test_forward_labels_and_cohort_parity(self):
        folder = P / "full/observations"
        if not folder.exists():
            self.skipTest("Full forward observations are not installed")
        with duckdb.connect() as db:
            db.read_parquet(str(folder / "*/*/*.parquet"), hive_partitioning=True).create_view("obs")
            bad = db.execute("""SELECT count(*) FROM obs WHERE split IS DISTINCT FROM 'forward'
                OR available_at IS NULL OR label_available_at IS NULL OR available_at < ?
                OR label_available_at > ? OR label_available_at - available_at != horizon * 60000""",
                             [ms(FWD), ms(END)]).fetchone()[0]
            self.assertEqual(bad, 0)
            duplicate = db.execute("""SELECT count(*) FROM
                (SELECT symbol, available_at, horizon FROM obs GROUP BY ALL HAVING count(*) > 1)""").fetchone()[0]
            self.assertEqual(duplicate, 0)
            panel = P / "results/observations"
            if panel.exists():
                db.read_parquet(str(panel / "*/*/*.parquet"), hive_partitioning=True).create_view("panel")
                diff = db.execute("""WITH projected AS (
                    SELECT symbol, available_at, horizon, label_available_at, ret15, quote60, range_pct, signed_ret
                    FROM obs WHERE symbol IN (SELECT unnest(?))
                ), original AS (
                    SELECT symbol, available_at, horizon, label_available_at, ret15, quote60, range_pct, signed_ret
                    FROM panel
                )
                SELECT count(*) FROM (
                    (SELECT * FROM original EXCEPT ALL SELECT * FROM projected)
                    UNION ALL
                    (SELECT * FROM projected EXCEPT ALL SELECT * FROM original)
                )""", [sorted(PANEL)]).fetchone()[0]
                self.assertEqual(diff, 0)
            for cohort, symbols in COHORTS.items():
                df = db.execute("""SELECT horizon, count(*) AS n, count(DISTINCT symbol) AS symbols,
                    count(*) FILTER (WHERE rank_pct > .8) AS flow FROM obs
                    WHERE symbol IN (SELECT unnest(?)) GROUP BY horizon ORDER BY horizon""", [sorted(symbols)]).df()
                counts = csv(P / cohort, "counts").query("split == 'forward'").sort_values("horizon")
                np.testing.assert_array_equal(df[["horizon", "n", "symbols"]], counts[["horizon", "n", "symbols"]])
                cond = csv(P / cohort, "conditional")
                flow = cond[(cond.split == "forward") & (cond.condition == "Flow quintil superior")]
                np.testing.assert_array_equal(df.flow, flow.sort_values("horizon").n)

    def test_snapshot_ranking(self):
        path = P / "full/snapshots.parquet"
        if not path.exists():
            self.skipTest("Full forward snapshots are not installed")
        with duckdb.connect() as db:
            snapshots = db.read_parquet(str(path))
            self.assertFalse(set(ENDPOINTS) & set(snapshots.columns))
            snapshots.create_view("snap")
            n, bad = db.execute("""WITH expected AS (
                SELECT *, row_number() OVER (PARTITION BY available_at ORDER BY quote60 DESC, symbol) AS r,
                    (rank() OVER (PARTITION BY available_at ORDER BY quote60)
                    + (count(*) OVER (PARTITION BY available_at, quote60)-1)/2.0)
                    /count(*) OVER (PARTITION BY available_at) AS pct FROM snap)
                SELECT count(*), count(*) FILTER (WHERE rank IS DISTINCT FROM r OR
                    rank_pct IS DISTINCT FROM pct OR available_at < ? OR available_at >= ?) FROM expected""",
                                [ms(FWD), ms(END)]).fetchone()
            self.assertGreater(n, 0)
            self.assertEqual(bad, 0)

    def test_page_three_cohorts(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Streamlit AppTest is not installed")
        if not all((P / c / "summary.json").exists() for c in ("full", "rest", "results")):
            self.skipTest("The three cohort summaries are not installed")
        page = AppTest.from_file(str(P.parent / "pages/v14_validation.py")).run(timeout=60)
        for label in ("Panel original", "Activos restantes", "Universo completo"):
            page.radio[0].set_value(label).run(timeout=60)
            self.assertFalse(page.exception)
            self.assertGreater(len(page.metric), 0)
            self.assertIn(label, page.info[0].value)

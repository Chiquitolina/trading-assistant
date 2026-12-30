"""Forward-only sensitivity diagnostics for frozen V1.4.0 outputs."""
import argparse
import json
from pathlib import Path
import tempfile

import duckdb
import numpy as np
import pandas as pd

from .validate import COLS, date_range, lit

DAYS = pd.to_datetime(date_range("forward"))
REPS = 20000


def interval(daily, block):
    values = daily.set_index("day")[["numerator", "n"]].reindex(DAYS, fill_value=0).to_numpy()
    rng = np.random.default_rng(130719)
    starts = rng.integers(0, len(values), size=(REPS, int(np.ceil(len(values) / block))))
    ix = (starts[:, :, None] + np.arange(block)) % len(values)
    totals = values[ix.reshape(REPS, -1)[:, :len(values)]].sum(axis=1)
    valid = totals[:, 1] > 0
    if not valid.any():
        return np.nan, np.nan
    return np.quantile(totals[valid, 0] / totals[valid, 1], [.025, .975])


def daily_effect(db, subset="true", value="range_pct", keys="day,vb,rb"):
    return db.sql(f"""
        WITH strata AS (
            SELECT {keys}, count(*) FILTER (WHERE treated) nt,
                   sum({value}) FILTER (WHERE treated) st,
                   avg({value}) FILTER (WHERE NOT treated) ac
            FROM obs WHERE {subset} GROUP BY ALL
        )
        SELECT day, sum(nt) total_treated,
               coalesce(sum(nt) FILTER (WHERE ac IS NOT NULL),0) n,
               coalesce(sum(st-nt*ac),0) numerator
        FROM strata GROUP BY day ORDER BY day
    """).df()


def describe(frame, block=3):
    total = frame.total_treated.sum()
    n = frame.n.sum()
    lo, hi = interval(frame, block)
    return dict(treated=int(total), matched=int(n), coverage=n / total if total else np.nan,
                delta=frame.numerator.sum() / n if n else np.nan, lo=lo, hi=hi)


def diagnostics(db, h, reports):
    share = db.sql("""SELECT symbol, count(*) FILTER (WHERE treated) treated,
        sum(range_pct) FILTER (WHERE treated) treated_range_sum FROM obs
        GROUP BY symbol ORDER BY treated DESC,symbol""").df()
    share["share_treated"] = share.treated / share.treated.sum()
    share["share_treated_range"] = share.treated_range_sum.fillna(0) / share.treated_range_sum.sum()
    reports["concentration"].extend(share.assign(horizon=h).to_dict("records"))
    for k in (0, 1, 5):
        names = ",".join(lit(symbol) for symbol in share.symbol.iloc[:k])
        subset = f"symbol NOT IN ({names})" if k else "true"
        reports["concentration_sensitivity"].append(dict(horizon=h,excluded_top=k,
            **describe(daily_effect(db, subset))))
    # An exact order statistic of a single column, per horizon and universe.
    cap = db.sql("SELECT quantile_cont(range_pct, .99) FROM obs").fetchone()[0]
    for method, subset, value in [("raw","true","range_pct"),
            ("winsor99","true",f"least(range_pct,{cap})"),
            ("trim99",f"range_pct<={cap}","range_pct")]:
        reports["extremes"].append(dict(horizon=h, method=method, p99=cap,
            **describe(daily_effect(db, subset, value))))
    if h == 60:
        for phase in range(4):
            daily = daily_effect(db, f"(available_at // 900000) % 4 = {phase}")
            reports["phase60"].append(dict(horizon=h,phase=phase,**describe(daily)))
    for keys in ("day,vb,rb", "day,available_at,vb,rb"):
        daily = daily_effect(db, keys=keys)
        for block in (1, 3, 7):
            reports["dependence"].append(dict(horizon=h,strata=keys,block_days=block,
                **describe(daily,block)))


def evaluate(db, h, models, reports):
    selected = {r["model"]:r for r in models if r["horizon"] == h}
    filters = " AND ".join(f"isfinite({x})" for x in [*COLS,"range_pct","signed_ret"])
    for j, endpoint in enumerate(("range_pct","signed_ret")):
        terms = []
        for name, k in (("price_vol",5),("plus_flow",11)):
            model = selected[name]
            if model["features"] != COLS[:k]:
                raise ValueError(f"Unexpected frozen features for {name}")
            prediction = " + ".join([str(model["intercept"][j])] + [
                f"(({x}) - ({mu}))/({sd})*({beta[j]})"
                for x,mu,sd,beta in zip(model["features"],model["mean"],model["std"],model["beta"])
            ])
            terms.append(f"sum(abs({endpoint}-({prediction}))) {name}")
        daily = db.sql(f"SELECT day,count(*) n,{','.join(terms)} FROM obs WHERE {filters} GROUP BY day").df()
        daily["numerator"] = daily.plus_flow - daily.price_vol
        n = daily.n.sum()
        lo,hi = interval(daily,3)
        reports["mae_bootstrap"].append(dict(horizon=h,endpoint=endpoint,n=int(n),
            price_mae=daily.price_vol.sum()/n,flow_mae=daily.plus_flow.sum()/n,
            flow_minus_price=daily.numerator.sum()/n,lo=lo,hi=hi))


def run(directory):
    models = json.loads((directory/"frozen_models.json").read_text())
    scope = json.loads((directory/"summary.json").read_text())["scope"]
    if scope not in ("full","panel"):
        raise ValueError(f"Unexpected universe: {scope}")
    panel = json.loads(Path(__file__).with_name("universe.json").read_text())["panel"]
    filters = {scope:"true"}
    if scope == "full":
        filters["rest"] = "symbol NOT IN (" + ",".join(map(lit,panel)) + ")"
    with tempfile.TemporaryDirectory(dir=directory) as work:
        db = duckdb.connect(config={"threads":2,"memory_limit":"768MB","temp_directory":work})
        try:
            for label,subset in filters.items():
                reports = {k:[] for k in ("concentration","concentration_sensitivity","extremes",
                                           "phase60","dependence","mae_bootstrap")}
                for h in (15,60):
                    path = lit(directory/"observations/day=*/horizon=*/*.parquet")
                    db.execute(f"""CREATE OR REPLACE VIEW obs AS SELECT *, rank_pct>.8 treated
                        FROM read_parquet({path},hive_partitioning=true)
                        WHERE split='forward' AND horizon={h} AND {subset}""")
                    if not db.sql("SELECT EXISTS(SELECT 1 FROM obs)").fetchone()[0]:
                        raise ValueError(f"Empty {label} horizon {h}")
                    diagnostics(db,h,reports)
                    evaluate(db,h,models,reports)
                for key,rows in reports.items():
                    name = f"robust_{label}_{key}.csv"
                    staged = Path(work)/name
                    pd.DataFrame(rows).assign(scope=label).to_csv(staged,index=False)
                    staged.replace(directory/name)
        finally:
            db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    run(parser.parse_args().directory)

"""Compare frozen historical tables and attribute December differences on common keys."""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parent
FEATURES = 'ret15 ret60 er15 vol15 vol60 quote15 quote60 quote240 rvol15 imb15 imb60 accel60 type btc_ret60'.split()
LABELS = 'label_available_at return_pct up_pct down_pct range_pct signed_ret continuation reversal split vb rb day'.split()


def historical(old, full):
    rows = []

    def add(table, keys, metric, a, b, presence='both'):
        numeric = pd.notna(a) and pd.notna(b)
        delta = b - a if numeric else None
        equal = presence == 'both' and (
            (pd.isna(a) and pd.isna(b)) or
            (numeric and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-10)))
        rows.append(dict(table=table, **keys, metric=metric, v13=a, v14=b,
                         delta=delta, presence=presence, within_tolerance=equal))

    for table, extra in [('conditional', ['condition']), ('matched', ['condition', 'endpoint']),
                         ('incremental', ['endpoint', 'model'])]:
        keys = ['split', 'horizon', *extra]
        left = pd.read_csv(old / f'{table}.csv').rename(columns={'n_check': 'n_eval'})
        if 'split' not in left:
            left['split'] = 'check'
        right = pd.read_csv(full / f'{table}.csv').query("split != 'forward'")
        metrics = [m for m in left.columns if m not in keys and m in right.columns]
        paired = left.merge(right, on=keys, how='outer', validate='one_to_one',
                            suffixes=('_a', '_b'), indicator=True)
        for row in paired.to_dict('records'):
            for m in metrics:
                add(table, {k: row[k] for k in keys}, m, row[m+'_a'], row[m+'_b'], row['_merge'])

    counts = pd.read_csv(full / 'counts.csv').query("split != 'forward'")
    summary = json.loads((old / 'summary.json').read_text())
    add('summary', {}, 'coin_observations', summary['coin_observations'], counts.n.sum())
    return pd.DataFrame(rows)


def december(c, panel, full):
    rows = []
    panel_symbols = json.loads((panel / 'summary.json').read_text())['requested_symbols']
    c.execute('CREATE TEMP TABLE members AS SELECT unnest(?) AS symbol', [panel_symbols])
    for horizon in (0, 15, 60):
        source = 'labels' if horizon else 'snapshots'
        pattern = f'observations/*/horizon={horizon}/*.parquet' if horizon else 'snapshots.parquet'
        for view, directory in [('p', panel), ('f', full)]:
            path = str(directory / pattern).replace("'", "''")
            c.execute(f"CREATE OR REPLACE TEMP VIEW {view} AS SELECT * FROM read_parquet('{path}', hive_partitioning=true)")

        def record(section, group, values):
            rows.extend(dict(source=source, horizon=horizon or None, section=section,
                             population=group, metric=k, value=v) for k, v in values.items())

        def check_keys(view):
            duplicate, missing = c.execute(f"""
                SELECT coalesce(sum(n-1),0), coalesce(sum(n) FILTER
                       (WHERE symbol IS NULL OR available_at IS NULL),0)
                FROM (SELECT symbol, available_at, count(*) n FROM {view} GROUP BY ALL)
            """).fetchone()
            if duplicate or missing:
                raise ValueError(f'{view} {source} {horizon}: duplicate={duplicate}, null={missing}')

        check_keys('p')
        check_keys('f')
        cols = FEATURES + (LABELS if horizon else [])
        fields = [f'p.{k} AS p_{k}, f.{k} AS f_{k}' for k in cols + ['rank', 'rank_pct', 'panel_n', 'breadth', 'dispersion', 'new_top10', 'persist_top10']]
        c.execute(f"""
            CREATE OR REPLACE TEMP TABLE paired AS
            SELECT p.symbol IS NOT NULL AS in_panel, f.symbol IS NOT NULL AS in_full,
                   {', '.join(fields)}
            FROM p FULL JOIN (SELECT * FROM f SEMI JOIN members USING(symbol)) f
            USING(symbol,available_at)
        """)
        counts = c.execute("""
            SELECT count(*) FILTER (WHERE in_panel AND in_full) AS common,
                   count(*) FILTER (WHERE NOT in_panel) AS full_only_panel_symbols,
                   count(*) FILTER (WHERE NOT in_full) AS panel_only
            FROM paired
        """).df().iloc[0].to_dict()
        counts['full_other_symbols'] = c.execute('SELECT count(*) FROM f ANTI JOIN members USING(symbol)').fetchone()[0]
        record('keys', 'all', counts)
        mismatch = ','.join(f'count(*) FILTER (WHERE p_{k} IS DISTINCT FROM f_{k}) AS "{k}"' for k in cols)
        common = ' FROM paired WHERE in_panel AND in_full'
        record('exact_mismatches', 'common', c.execute('SELECT '+mismatch+common).df().iloc[0].to_dict())
        metrics = c.execute("""
            SELECT count(*) FILTER (WHERE p_rank<>f_rank) AS rank_changed,
                   avg(abs(p_rank-f_rank)) AS mean_abs_rank_change,
                   avg(p_panel_n) AS mean_panel_n, avg(f_panel_n) AS mean_full_n,
                   avg(abs(p_breadth-f_breadth)) AS mean_abs_breadth_change,
                   avg(abs(p_dispersion-f_dispersion)) AS mean_abs_dispersion_change,
                   count(*) FILTER (WHERE (p_rank<=10)<>(f_rank<=10)) AS top10_changed,
                   count(*) FILTER (WHERE p_new_top10<>f_new_top10) AS new_top10_changed,
                   count(*) FILTER (WHERE p_persist_top10<>f_persist_top10) AS persist_top10_changed,
                   avg(abs(p_rank_pct-f_rank_pct)) AS mean_abs_percentile_change,
                   count(*) FILTER (WHERE ceil(5*p_rank_pct)<>ceil(5*f_rank_pct)) AS quintile_changed,
                   count(*) FILTER (WHERE p_rank_pct>.8 AND f_rank_pct<=.8) AS left_top_quintile,
                   count(*) FILTER (WHERE p_rank_pct<=.8 AND f_rank_pct>.8) AS entered_top_quintile,
                   count(*) FILTER (WHERE p_rank_pct>.8 AND f_rank_pct>.8) AS stayed_top_quintile
        """ + common).df().iloc[0].to_dict()
        record('ranks', 'common', metrics)

        if horizon:
            # At fixed keys and outcomes only the assignment changes. The other
            # populations quantify residual coverage and universe composition.
            populations = {
                'panel': 'SELECT day,vb,rb,range_pct,rank_pct FROM p',
                'common_panel_rank': 'SELECT p_day,p_vb,p_rb,p_range_pct,p_rank_pct'+common,
                'common_full_rank': 'SELECT p_day,p_vb,p_rb,p_range_pct,f_rank_pct'+common,
                'full_panel_symbols': 'SELECT day,vb,rb,range_pct,rank_pct FROM f SEMI JOIN members USING(symbol)',
                'full': 'SELECT day,vb,rb,range_pct,rank_pct FROM f',
            }
            for group, query in populations.items():
                result = c.execute(f"""
                    WITH sample(day,vb,rb,y,r) AS ({query}), strata AS (
                      SELECT day,vb,rb,count(*) n,sum(y) total,
                             count(*) FILTER (WHERE r>.8) t,sum(y) FILTER (WHERE r>.8) yt
                      FROM sample GROUP BY ALL
                    ) SELECT sum(n) n, sum(t) top_n, sum(total)/sum(n) baseline_range,
                             sum(yt)/nullif(sum(t),0) top_range,
                             sum(t) FILTER (WHERE n>t) matched_n,
                             sum(yt-t*(total-yt)/nullif(n-t,0)) /
                               nullif(sum(t) FILTER (WHERE n>t),0) matched_delta
                      FROM strata
                """).df().iloc[0].to_dict()
                record('decomposition', group, result)
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, default in [('old', ROOT.parent/'v13/full_results'), ('full', ROOT/'full'),
                          ('panel', ROOT/'results'), ('out', ROOT/'audit_full')]:
        parser.add_argument('--'+name, type=Path, default=default)
    args = parser.parse_args()
    parity = historical(args.old, args.full)
    with TemporaryDirectory() as scratch, duckdb.connect(config={
        'threads': 1, 'memory_limit': '384MB', 'temp_directory': scratch,
        'preserve_insertion_order': 'false',
    }) as c:
        ranks = december(c, args.panel, args.full)
    args.out.mkdir(parents=True, exist_ok=True)
    for df, name in [(parity, 'parity.csv'), (ranks, 'rank_change.csv')]:
        path = args.out / name
        df.to_csv(path.with_suffix('.tmp'), index=False)
        path.with_suffix('.tmp').replace(path)


if __name__ == '__main__':
    main()

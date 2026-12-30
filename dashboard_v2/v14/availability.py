"""Retrospective coverage sensitivity only. Does not alter census rank or fitting."""
from .robust import *
def main():
    root=Path(__file__).parent
    directory=root/'full'
    panel=json.loads((root/'universe.json').read_text())['panel']
    db=duckdb.connect(config={'threads':2,'memory_limit':'900MB'})
    base=lit(directory/'observations/day=*/horizon=*/*.parquet')
    db.execute(f"""CREATE VIEW data AS SELECT *,rank_pct>.8 treated FROM read_parquet({base},hive_partitioning=true)""")
    daily=db.sql("""SELECT day,horizon,count(*) n,count(DISTINCT symbol) symbols,min(panel_n) min_active,
       max(panel_n) max_active,avg(range_pct) mean_range,avg(range_pct) FILTER (WHERE treated) top_range,
       avg(breadth) obs_weighted_breadth,avg(btc_ret60) obs_weighted_btc_ret60 FROM data GROUP BY ALL ORDER BY day,horizon""").df()
    daily.to_csv(directory/'daily_coverage.csv',index=False)
    rows=[]
    for name,test in [('full','TRUE'),('rest','symbol NOT IN ('+','.join(map(lit,panel))+')')]:
        for h in (15,60):
            db.execute(f"CREATE OR REPLACE VIEW obs AS SELECT * FROM data WHERE horizon={h} AND {test}")
            d=daily_effect(db)
            for label,x in [('all',d),('through_27',d[d.day<pd.Timestamp('2026-12-28')]),('only_28',d[d.day==pd.Timestamp('2026-12-28')])]:
                rows.append(dict(cohort=name,horizon=h,period=label,n=x.n.sum(),delta=x.numerator.sum()/x.n.sum()))
    pd.DataFrame(rows).to_csv(directory/'availability_sensitivity.csv',index=False)
if __name__=='__main__':main()

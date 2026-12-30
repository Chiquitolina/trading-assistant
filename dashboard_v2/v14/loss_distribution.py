"""Descriptive loss sensitivity by symbol and non-overlapping phase."""
from .robust import *
def main():
    r=Path(__file__).parent
    root=r/'full'
    models=json.loads((root/'frozen_models.json').read_text())
    panel=json.loads((r/'universe.json').read_text())['panel']
    db=duckdb.connect(config={'threads':2,'memory_limit':'750MB'})
    groups=[];sensitivity=[]
    for h in (15,60):
        errors=[]
        for name in ['price_vol','plus_flow']:
            m=next(x for x in models if x['horizon']==h and x['model']==name)
            prediction=' + '.join([str(m['intercept'][0])]+[f"(({x})-({mu}))/({sd})*({b[0]})" for x,mu,sd,b in zip(m['features'],m['mean'],m['std'],m['beta'])])
            errors.append(f'abs(range_pct-({prediction})) {name}')
        path=lit(root/f'observations/day=*/horizon={h}/*.parquet')
        db.execute(f"""CREATE OR REPLACE TABLE losses AS SELECT symbol,day,(available_at//900000)%4 as phase,range_pct,{','.join(errors)},plus_flow-price_vol as diff FROM read_parquet({path},hive_partitioning=true) WHERE btc_ret60 IS NOT NULL AND dispersion IS NOT NULL""")
        a=db.sql("SELECT symbol,count(*) n,sum(diff) total,avg(diff) delta,avg(price_vol) price_mae,avg(plus_flow) flow_mae FROM losses GROUP BY symbol ORDER BY total,symbol").df()
        groups.append(a.assign(horizon=h,panel=a.symbol.isin(panel)))
        best=','.join(map(lit,a.symbol.head(5)))
        options={'all':'true','remove_best5':f'symbol NOT IN ({best})','remove_high1':'range_pct<=(SELECT quantile_cont(range_pct,.99) FROM losses)'}
        if h==60:options.update({f'phase{i}':f'phase={i}' for i in range(4)})
        for name,where in options.items():
            d=db.sql(f"SELECT day,count(*) n,sum(diff) numerator FROM losses WHERE {where} GROUP BY day").df()
            lo,hi=interval(d,3)
            sensitivity.append(dict(horizon=h,scenario=name,n=d.n.sum(),delta=d.numerator.sum()/d.n.sum(),lo=lo,hi=hi))
    pd.concat(groups).to_csv(root/'loss_symbols.csv',index=False)
    pd.DataFrame(sensitivity).to_csv(root/'loss_sensitivity.csv',index=False)
if __name__=='__main__':main()

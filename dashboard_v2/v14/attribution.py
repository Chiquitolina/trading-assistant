"""Post-protocol diagnostics, never fit on forward data."""
from .robust import *
def main():
    root=Path(__file__).parent
    panel=json.loads((root/'universe.json').read_text())['panel']
    db=duckdb.connect(config={'threads':2,'memory_limit':'800MB'})
    sub='symbol IN ('+','.join(map(lit,panel))+')'
    rows=[];states=[]
    for h in (15,60):
        for context in ('results','full'):
            path=lit(root/context/'observations/day=*/horizon=*/*.parquet')
            db.execute(f"""CREATE OR REPLACE VIEW population AS SELECT *,rank_pct>.8 treated FROM read_parquet({path},hive_partitioning=true) WHERE horizon={h}""")
            db.execute(f'CREATE OR REPLACE VIEW obs AS SELECT * FROM population WHERE {sub}')
            for training in ('results','full'):
                reports={'mae_bootstrap':[]}
                evaluate(db,h,json.loads((root/training/'frozen_models.json').read_text()),reports)
                for row in reports['mae_bootstrap']:
                    rows.append(dict(training=training,context=context,**row))
        db.execute('CREATE OR REPLACE VIEW obs AS SELECT * FROM population')
        for state in ['btc_ret60>0','btc_ret60<0','breadth>=.7','breadth<=.3','breadth>.3 AND breadth<.7']:
            d=daily_effect(db,state)
            states.append(dict(horizon=h,state=state,days=len(d),matched=d.n.sum(),delta=d.numerator.sum()/d.n.sum()))
    pd.DataFrame(rows).to_csv(root/'audit_full/crossed_mae.csv',index=False)
    pd.DataFrame(states).to_csv(root/'audit_full/context_sensitivity.csv',index=False)
if __name__=='__main__':main()

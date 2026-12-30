"""Evaluate fixed coefficients without estimating a second model on a subset."""
from .validate import *
def score(c,source,out):
    saved=(source/'frozen_models.json').read_text()
    coeff=json.loads(saved)
    rows=[]
    for h in (15,60):
        models=[x for x in coeff if x['horizon']==h]
        mu=np.array(models[-1]['intercept'])
        for split in ('check','forward'):
            cur=c.execute(f"SELECT {','.join(COLS)},range_pct,signed_ret FROM obs WHERE horizon=? AND split=? AND btc_ret60 IS NOT NULL AND dispersion IS NOT NULL",[h,split])
            n=0;base=np.zeros((2,2));errors={m['model']:np.zeros((2,2)) for m in models}
            for batch in cur.fetch_record_batch(65536):
                z=np.column_stack([col.to_numpy() for col in batch.columns])
                z=z[np.isfinite(z).all(1)]
                n+=len(z);y=z[:,14:]
                r=y-mu;base[0]+=abs(r).sum(0);base[1]+=(r*r).sum(0)
                for m in models:
                    k=len(m['features']);x=(z[:,:k]-m['mean'])/m['std']
                    r=y-(x@np.asarray(m['beta'])+mu)
                    errors[m['model']][0]+=abs(r).sum(0);errors[m['model']][1]+=(r*r).sum(0)
            if not n:raise ValueError('Empty subgroup')
            for m in models:
                for j,ep in enumerate(('range_pct','signed_ret')):
                    err=errors[m['model']]
                    rows.append(dict(split=split,horizon=h,endpoint=ep,model=m['model'],n_train=m['n_train'],n_eval=n,mae=err[0,j]/n,mean_baseline_mae=base[0,j]/n,oos_r2=1-err[1,j]/base[1,j]))
    pd.DataFrame(rows).to_csv(out/'incremental.csv',index=False)
    (out/'frozen_models.json').write_text(saved)

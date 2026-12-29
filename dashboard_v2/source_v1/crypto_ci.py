import pandas as pd,numpy as np,pathlib as P
r=P.Path(__file__).resolve().parent/'results'
a=pd.read_csv(r/'cohorts-2026-11.csv');t=pd.read_csv(r/'asset_types.csv');c=t[t.underlying_type=='COIN'].symbol
a=a[a.symbol.isin(c)&(a.horizon==15)].copy();a['s']=a.signed_ret*a.n;d=a.groupby(['cohort','day'])[['s','n']].sum().reset_index();rng=np.random.default_rng(719);out=[]
for k,g in d.groupby('cohort'):
 n=len(g);ix=((rng.integers(0,n,(1000,int(np.ceil(n/3))))[:,:,None]+np.arange(3))%n).reshape(1000,-1)[:,:n];v=g.s.to_numpy()[ix].sum(1)/g.n.to_numpy()[ix].sum(1);out.append({'cohort':k,'n':g.n.sum(),'mean':g.s.sum()/g.n.sum(),'lo':np.quantile(v,.025),'hi':np.quantile(v,.975)})
pd.DataFrame(out).to_csv(r/'crypto_15m_block_ci.csv',index=False)

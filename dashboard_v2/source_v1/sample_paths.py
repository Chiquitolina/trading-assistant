"""Deterministic hourly sample, supplementary to all-minute aggregates."""
import numpy as np,pandas as pd,pathlib as P
from analyze import features,segment
R=P.Path(__file__).resolve().parent
rows=[]
for p in sorted((R/'data').glob('*-2026-11.parquet')):
 d=pd.read_parquet(p)
 for _,g in d.groupby(segment(d)):
  g=g.reset_index(drop=True);f=features(g);c=g.close.to_numpy();hi=g.high.to_numpy();lo=g.low.to_numpy()
  idx=np.flatnonzero(((g.time.to_numpy()+60000)%3600000==0)&(g.trades.to_numpy()>0)&np.isfinite(f.vol15)&(f.vol15>0))
  for h in [15,60,240]:
   ii=idx[idx+h<len(g)]
   if not len(ii):continue
   j=ii[:,None]+np.arange(1,h+1)
   up=(hi[j]/c[ii,None]-1)*100;dn=(lo[j]/c[ii,None]-1)*100
   for typ,b in [('fixed_0.2',np.full(len(ii),.2)),('fixed_0.5',np.full(len(ii),.5)),('vol_1x',f.vol15.to_numpy()[ii]),('vol_2x',2*f.vol15.to_numpy()[ii]),('vol_3x',3*f.vol15.to_numpy()[ii])]:
    a=up>=b[:,None];z=dn<=-b[:,None];ua=np.where(a.any(1),a.argmax(1)+1,0);da=np.where(z.any(1),z.argmax(1)+1,0)
    first=np.minimum(np.where(ua==0,h+1,ua),np.where(da==0,h+1,da));order=np.where(first==h+1,'NEITHER',np.where(ua==da,'AMBIGUOUS',np.where(ua==first,'UP','DOWN')))
    before=np.arange(1,h+1)[None,:]<first[:,None]
    adv=np.where(order=='UP',np.maximum(0,-np.where(before,dn,np.inf).min(1)),np.where(order=='DOWN',np.maximum(0,np.where(before,up,-np.inf).max(1)),np.nan))
    rows.append(pd.DataFrame({'symbol':p.name.removesuffix('-2026-11.parquet'),'available_at':g.time.to_numpy()[ii]+60000,'reference':c[ii],'horizon':h,'barrier_type':typ,'barrier_pct':b,'up_time':ua,'down_time':da,'order':order,'prior_adverse_pct':adv,'ret':100*(c[ii+h]/c[ii]-1),'up':up.max(1),'down':dn.min(1),'ret15':f.ret15.to_numpy()[ii],'vol15':f.vol15.to_numpy()[ii],'imb15':f.imb15.to_numpy()[ii]}))
a=pd.concat(rows,ignore_index=True);a.to_parquet(R/'results'/'sample_paths.parquet',index=False)
b=a.groupby(['horizon','barrier_type','order'],as_index=False).agg(n=('order','size'),mean_prior_adverse=('prior_adverse_pct','mean'),mean_barrier=('barrier_pct','mean'))
b['rate']=b.n/b.groupby(['horizon','barrier_type']).n.transform('sum');b.to_csv(R/'results'/'sample_path_summary.csv',index=False)
print(len(a), 'sample path rows',len(a[['symbol','available_at']].drop_duplicates()),'unique observations')

import numpy as np,pandas as pd,pathlib as P,json, argparse
from collections import defaultdict
ROOT=P.Path(__file__).resolve().parent
HORIZONS=[1,3,5,10,15,30,60,120,240]
BARRIERS=np.array([.10,.20,.30,.50,.75,1,1.5,2])
COSTS=[.06,.12,.16]
def div(a,b):
 return np.divide(a,b,out=np.zeros_like(a,dtype=float),where=b!=0)
def features(d):
 c=d.close; r=np.log(c).diff(); q=d.quote; tk=d.taker_quote
 f=pd.DataFrame(index=d.index)
 for w in [5,15,30,60,240]:
  f[f'ret{w}']=100*(c/c.shift(w)-1)
  f[f'er{w}']=abs(r.rolling(w).sum())/r.abs().rolling(w).sum().replace(0,np.nan)
  f[f'vol{w}']=100*np.sqrt(r.pow(2).rolling(w).sum())
  f[f'quote{w}']=q.rolling(w).sum()
  f[f'imb{w}']=2*tk.rolling(w).sum()/f[f'quote{w}'].replace(0,np.nan)-1
 f['rvol15']=f.quote15/(q.shift(15).rolling(240).mean()*15).replace(0,np.nan)
 return f
def labels(d):
 c=d.close.to_numpy(); high=d.high.to_numpy();low=d.low.to_numpy(); n=len(c); N=n-1
 up=np.full(N,-np.inf);dn=np.full(N,np.inf);tu=np.zeros(N,np.int16);td=tu.copy()
 first_up=np.zeros((len(BARRIERS),N),np.int16);first_dn=first_up.copy()
 path=np.zeros(N);sq=path.copy();turns=np.zeros(N,np.int16);prev=np.zeros(N)
 for k in range(1,min(240,n-1)+1):
  m=n-k;ref=c[:m]; u=100*(high[k:]/ref-1);l=100*(low[k:]/ref-1)
  mask=u>up[:m];tu[:m][mask]=k;up[:m]=np.maximum(up[:m],u)
  mask=l<dn[:m];td[:m][mask]=k;dn[:m]=np.minimum(dn[:m],l)
  r=np.log(c[k:]/c[k-1:n-1]);path[:m]+=np.abs(r);sq[:m]+=r*r
  sign=np.sign(r);turns[:m]+=(prev[:m]*sign<0);prev[:m]=sign
  for j,b in enumerate(BARRIERS):
   a=first_up[j,:m];z=first_dn[j,:m];a[(a==0)&(u>=b)]=k;z[(z==0)&(l<=-b)]=k
  if k not in HORIZONS:continue
  ret=100*(c[k:]/ref-1)
  y=pd.DataFrame({'ret':ret,'up':up[:m].copy(),'down':dn[:m].copy(),'time_up':tu[:m].copy(),'time_down':td[:m].copy(),'range':up[:m]-dn[:m],'eff':div(abs(np.log(c[k:]/ref)),path[:m]),'vol':100*np.sqrt(sq[:m]),'turns':turns[:m].copy()})
  yield k,y,first_up[:,:m].copy(),first_dn[:,:m].copy()
def summary(y):
 r=y.ret.to_numpy(); u=y.up.to_numpy();dn=y.down.to_numpy()
 return {'n':len(y),'mean_ret':r.mean(),'mean_abs_ret':abs(r).mean(),'p_up':(r>0).mean(),'mean_up':u.mean(),'mean_down':dn.mean(),'mean_eff':y.eff.mean(),'mean_vol':y.vol.mean(),'mean_range':y.range.mean(),'median_range':y.range.median(),'mean_time_up':y.time_up.mean(),'mean_time_down':y.time_down.mean(),'mean_turns':y.turns.mean(),**{f'p_range_gt_{x:g}':(np.maximum(u,-dn)>=x).mean() for x in COSTS}}
def daily_summary(y, past=None):
 z=y.copy()
 z['abs_ret']=z.ret.abs();z['positive']=z.ret>0
 for x in COSTS:z[f'p_range_gt_{x:g}']=np.maximum(z.up,-z.down)>=x
 agg={'n':('ret','size'),'mean_ret':('ret','mean'),'mean_abs_ret':('abs_ret','mean'),'p_up':('positive','mean'),'mean_up':('up','mean'),'mean_down':('down','mean'),'mean_eff':('eff','mean'),'mean_vol':('vol','mean'),'mean_range':('range','mean'),'median_range':('range','median'),'mean_time_up':('time_up','mean'),'mean_time_down':('time_down','mean'),'mean_turns':('turns','mean')}
 agg.update({f'p_range_gt_{x:g}':(f'p_range_gt_{x:g}','mean') for x in COSTS})
 if past is not None:
  z['continuation']=past*z.ret>0;z['reversal']=past*z.ret<0;z['signed_ret']=np.sign(past)*z.ret
  agg.update({k:(k,'mean') for k in ['continuation','reversal','signed_ret']})
 return z.groupby('day').agg(**agg).reset_index().to_dict('records')
def segment(d):
 return np.r_[True,np.diff(d.time.to_numpy())!=60000].cumsum()
def analyze(month, shard=0, shards=1):
 files=sorted((ROOT/'data').glob(f'*-{month}.parquet'))[shard::shards]; suffix=f'-part{shard}' if shards>1 else ''; daily=[];by_asset=[];bar=[];coh=[];chart=[];flow=[]
 for file in files:
  symbol=file.name.removesuffix(f'-{month}.parquet');d=pd.read_parquet(file);d['day']=pd.to_datetime(d.time,unit='ms',utc=True).dt.strftime('%Y-%m-%d')
  for day,g in d.groupby('day'):
   candles=g.assign(bucket=(g.time//900000)*900000).groupby('bucket').agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),quote=('quote','sum'),taker=('taker_quote','sum'),count=('time','size')).reset_index()
   chart.append({'symbol':symbol,'day':day,'candles':candles.round(9).values.tolist()})
  for _,g in d.groupby(segment(d)):
   g=g.reset_index(drop=True)
   if len(g)<2:continue
   f=features(g)
   # comparable historical panel: timestamp of last closed candle
   q=f.quote60.to_numpy(); r=f.ret60.to_numpy(); im=f.imb60.to_numpy()
   valid=(g.trades.to_numpy()>0)&np.isfinite(q)&np.isfinite(r)
   flow.append(pd.DataFrame({'symbol':symbol,'time':g.time[valid]+60000,'ret60':r[valid],'quote60':q[valid],'imb60':im[valid]}))
   for h,y,fu,fd in labels(g):
    m=len(y); ok=g.trades.iloc[:m].to_numpy()>0; y['day']=g.day.iloc[:m].to_numpy(); y['time']=g.time.iloc[:m].to_numpy()+60000
    daily.extend({'symbol':symbol,'horizon':h,**rec} for rec in daily_summary(y.loc[ok]))
    by_asset.append({'symbol':symbol,'horizon':h,**summary(y.loc[ok])}) if ok.any() else None
    for j,b in enumerate(BARRIERS):
     a=fu[j,ok];z=fd[j,ok];n=len(a)
     if not n:continue
     north=(a>0)&((z==0)|(a<z));south=(z>0)&((a==0)|(z<a));amb=(a>0)&(a==z)
     bar.append({'symbol':symbol,'horizon':h,'barrier_pct':b,'n':n,'up_first':int(north.sum()),'down_first':int(south.sum()),'ambiguous':int(amb.sum()),'neither':int(((a==0)&(z==0)).sum()),'upper_hit':int((a>0).sum()),'lower_hit':int((z>0).sum()),'sum_first_min':int(np.where(north,a,np.where(south,z,0)).sum())})
    x=f.iloc[:m];base=ok&np.isfinite(x.rvol15)&np.isfinite(x.er15)
    masks={'all_feature_eligible':base,'past_up':base&(x.ret15>0),'past_down':base&(x.ret15<0),'efficient':base&(x.er15>=.6),'erratic':base&(x.er15<=.2),'taker_buy':base&(x.imb15>=.2),'taker_sell':base&(x.imb15<=-.2),'high_rvol':base&(x.rvol15>=2)}
    for name,mask in masks.items():
     coh.extend({'symbol':symbol,'horizon':h,'cohort':name,**rec} for rec in daily_summary(y.loc[mask],x.ret15.loc[mask]))
  print(symbol,len(d),flush=True)
 for name,rows in [('daily',daily),('asset',by_asset),('barriers',bar),('cohorts',coh)]:
  pd.DataFrame(rows).to_csv(ROOT/'results'/f'{name}-{month}{suffix}.csv',index=False)
 (ROOT/'results'/f'candles-{month}{suffix}.json').write_text(json.dumps(chart,separators=(',',':'),allow_nan=False))
 if flow:
  p=pd.concat(flow,ignore_index=True)
  p['rank_quote_pct']=p.groupby('time').quote60.rank(pct=True)
  p['breadth']=p.ret60.gt(0).groupby(p.time).transform('mean')
  p['dispersion']=p.groupby('time').ret60.transform('std')
  p['panel_n']=p.groupby('time').symbol.transform('size')
  # Store context at 15-minute availability instants for viewer, not as model predictors
  p=p[p.time%900000==0]
  p.to_parquet(ROOT/'results'/f'flow15-{month}{suffix}.parquet',index=False)
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--month',default='2026-11');a.add_argument('--shard',type=int,default=0);a.add_argument('--shards',type=int,default=1);args=a.parse_args();analyze(args.month,args.shard,args.shards)

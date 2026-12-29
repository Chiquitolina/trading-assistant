"""Run repeatable analysis from audited raw partition directory, not Streamlit."""
import argparse, json, pathlib, hashlib, time
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from scipy.stats import norm
try:
 from .engine import *
except ImportError:
 from engine import *
RNG_SEED=130719
def holm(p):
    p=np.asarray(p,float);out=np.full(len(p),np.nan);idx=np.flatnonzero(np.isfinite(p));idx=idx[np.argsort(p[idx])];out[idx]=np.minimum(1,np.maximum.accumulate((len(idx)-np.arange(len(idx)))*p[idx]));return out
def block_ci(day_values,seed=RNG_SEED):
    # day_values columns = weighted sums, matched weights; fixed chronological days incl zeros
    a=day_values.to_numpy(float);n=len(a)
    if n<5 or a[:,1].sum()==0:return (np.nan,np.nan,np.nan)
    rng=np.random.default_rng(seed);ix=((rng.integers(0,n,(1000,int(np.ceil(n/3))))[:,:,None]+np.arange(3))%n).reshape(1000,-1)[:,:n]
    m=a[ix].sum(1);v=m[:,0]/np.where(m[:,1]>0,m[:,1],np.nan);v=v[np.isfinite(v)]
    if len(v)<100:return (np.nan,np.nan,np.nan)
    return np.quantile(v,.025),np.quantile(v,.975),min(1,2*min((np.sum(v<=0)+1)/(len(v)+1),(np.sum(v>=0)+1)/(len(v)+1)))
def describe(d):
    return dict(n=len(d),range_pct=d.range_pct.mean(),signed_ret=d.signed_ret.mean(),return_pct=d.return_pct.mean(),up_pct=d.up_pct.mean(),down_pct=d.down_pct.mean(),continuation=d.continuation.mean(),reversal=d.reversal.mean())
def conditions(d):
    out=[];matched=[]
    for (split,h),g in d.groupby(['split','horizon']):
        g=g.copy()
        g['vol_bin']=pd.cut(g.vol15,[-np.inf,.2,.5,np.inf],right=False,labels=False)
        g['ret_bin']=pd.cut(g.ret15.abs(),[-np.inf,.2,.5,np.inf],right=False,labels=False)
        out.append(dict(split=split,horizon=h,condition='Baseline',**describe(g)))
        days=pd.date_range('2026-09-02' if split=='explore' else '2026-10-17','2026-10-16' if split=='explore' else '2026-11-30').strftime('%Y-%m-%d')
        for name,fn in CONDITIONS.items():
            mask=fn(g).fillna(False)
            eligible=g.btc_ret60.notna() if name.startswith('BTC ') else pd.Series(True,index=g.index)
            a=g[mask&eligible];b=g[~mask&eligible]
            out.append(dict(split=split,horizon=h,condition=name,**describe(a)))
            for endpoint in ('range_pct','signed_ret'):
                # Compare treatment against control in matched DAY x volatility x momentum bins.
                keys=['day','vol_bin','ret_bin']
                aa=a.groupby(keys,observed=True)[endpoint].agg(['sum','count']).rename(columns={'sum':'s','count':'n'})
                bb=b.groupby(keys,observed=True)[endpoint].agg(['mean','size']).rename(columns={'mean':'control','size':'nc'})
                z=aa.join(bb,how='inner');z=z[(z.n>0)&(z.nc>0)]
                z['difference_sum']=z.s-z.n*z.control
                day=z.groupby('day')[['difference_sum','n']].sum().reindex(days,fill_value=0)
                n=int(z.n.sum());delta=z.difference_sum.sum()/n if n else np.nan
                lo,hi,p=block_ci(day)
                matched.append(dict(split=split,horizon=h,condition=name,endpoint=endpoint,n_treated=len(a),n_matched=n,n_control=int(z.nc.sum()),coverage=n/len(a) if len(a) else np.nan,delta=delta,lo=lo,hi=hi,p_boot=p))
    m=pd.DataFrame(matched);m['p_holm']=m.groupby('split').p_boot.transform(holm)
    return pd.DataFrame(out),m
def models(d):
    cols=['ret15','ret60','er15','vol15','vol60','rvol15','imb15','imb60','rank_pct','accel60','quote60','breadth','dispersion','btc_ret60']
    groups={'price_vol':cols[:5],'plus_flow':cols[:11],'plus_context':cols}
    rows=[]
    for h,g in d.groupby('horizon'):
        g=g.copy();g['quote60']=np.log1p(g.quote60);g=g.replace([np.inf,-np.inf],np.nan).dropna(subset=cols+['range_pct','signed_ret'])
        train=g[g.split=='explore'];test=g[g.split=='check']
        if len(train)<100 or len(test)<100:continue
        for endpoint in ['range_pct','signed_ret']:
            y=train[endpoint].to_numpy(); actual=test[endpoint].to_numpy();mean=y.mean()
            baseline=np.mean(np.abs(actual-mean))
            for name,c in groups.items():
                scaler=StandardScaler();x=scaler.fit_transform(train[c]);xt=scaler.transform(test[c])
                mod=Ridge(alpha=100).fit(x,y);pred=mod.predict(xt)
                rows.append(dict(horizon=h,endpoint=endpoint,model=name,n_train=len(train),n_check=len(test),mae=np.mean(abs(actual-pred)),mean_baseline_mae=baseline,oos_r2=1-np.sum((actual-pred)**2)/np.sum((actual-mean)**2)))
    return pd.DataFrame(rows)
def select(root,scope):
    u=json.loads((root/'universe.json').read_text()); audits=[]
    for p in (root/'audit').glob('*.json'):
        audits+=json.loads(p.read_text())
    a=pd.DataFrame(audits)
    verified=a[a.status=='verified']
    if scope=='pilot':
        syms=[s for s in u['pilot'] if verified[verified.symbol==s].month.nunique()==3]
    else:
        # Full universe analysis is prohibited until every candidate has a final audited status.
        complete=len(a)==len(u['candidates'])*3 and a.status.isin(['verified','absent']).all()
        if not complete:raise RuntimeError('Full inventory/download not complete; execute --scope pilot')
        syms=sorted(verified.symbol.unique())
    return u,a,syms
def run(root,out,scope):
    out.mkdir(parents=True,exist_ok=True);u,a,syms=select(root,scope)
    if not syms:raise RuntimeError('No eligible datasets')
    a.to_csv(out/'coverage.csv',index=False)
    a[a.symbol.isin(syms)].to_csv(out/'study_coverage.csv',index=False)
    snap=[];label=[]
    for i,s in enumerate(syms):
        d=load_symbol(root,s);typ=u['types'].get(s,'unknown')
        if d.empty:continue
        cs=causal_snapshots(d,s,typ);ls=build_symbol(d,s,typ)
        if not cs.empty:snap.append(cs)
        if not ls.empty:label.append(ls)
        if i%25==0:print('features',i+1,len(syms),flush=True)
    if not snap or not label:raise RuntimeError('No eligible references')
    sn=pd.concat(snap,ignore_index=True);lab=pd.concat(label,ignore_index=True)
    # Context within historical COIN only; all other types get separate context by type.
    ctx=pd.concat([context(x) for _,x in sn.groupby('type')],ignore_index=True)
    extra=['symbol','available_at','panel_n','rank','rank_pct','breadth','dispersion','btc_ret60','new_top10','persist_top10']
    d=lab.merge(ctx[extra],on=['symbol','available_at'],how='inner',validate='many_to_one')
    coin=d[d.type=='COIN'].copy()
    if coin.empty:raise RuntimeError('No COIN data')
    # preserve exact observed context independently of labels, never reveal label table in replay.
    ctx.to_parquet(out/'snapshots.parquet',index=False,compression='zstd')
    d.to_parquet(out/'observations.parquet',index=False,compression='zstd')
    summaries,matched=conditions(coin);summaries.to_csv(out/'conditional.csv',index=False);matched.to_csv(out/'matched.csv',index=False)
    models(coin).to_csv(out/'incremental.csv',index=False)
    info=dict(scope=scope,protocol_sha256=hashlib.sha256((Path(__file__).parent/'PROTOCOL.md').read_bytes()).hexdigest(),symbols=syms,pilot_expected=u['pilot'],candidate_count=len(u['candidates']),verified_partitions=int(a.status.eq('verified').sum()),status_counts=a.status.value_counts().to_dict(),coin_observations=len(coin),rows=len(d),unique_snapshots=len(ctx),first='2026-09-02',last='2026-11-30',split='2026-10-17',raw_retained_rows=int(a.loc[a.symbol.isin(syms),'retained_rows'].sum()),eligible_symbols=sorted(d.symbol.unique()),coin_symbols=sorted(coin.symbol.unique()),types=d.groupby('type').symbol.nunique().to_dict())
    (out/'summary.json').write_text(json.dumps(info,indent=2));print(info,flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--scope',choices=['pilot','full'],required=True);a=p.parse_args();run(a.root,a.out,a.scope)

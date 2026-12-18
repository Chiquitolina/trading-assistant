"""Exploratory V1.4, receipt-time alignment; no execution."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from .event_research import load,read,evaluate,summarize

WINDOWS=(1,3,5,10,15,30,60)

def trades_grid(rows):
    records=[]; last=None; epoch=0
    for r in rows:
        t=int(r['recv_ns']); e=r.get('data')
        if not e or r.get('gap') or (last is not None and e['a']!=last+1):
            epoch+=1; last=None
        if not e: continue
        last=e['a']; q=float(e['q']); records.append((t,epoch,-q if e['m'] else q,q))
    return pd.DataFrame(records,columns=['t','epoch','delta','volume']).sort_values('t')

def discover(d,tr):
    events=[]; rng=np.random.default_rng(42)
    if tr.empty:return pd.DataFrame(columns=['signal_ns','family','side'])
    for _,g in d.groupby('segment'):
        # At each whole second use only already available quotes and trades.
        g=g.copy();g.index=pd.to_datetime(g.available_ns,unit='ns',utc=True)
        z=g.resample('1s',label='right',closed='right').last().dropna(subset=['available_ns'])
        if len(z)< 180:continue
        t=z.index.asi8; tt=tr.t.to_numpy(); ix=np.searchsorted(tt,t,side='right')-1
        valid=ix>=0; ix=ix.clip(0); ep=tr.epoch.to_numpy()[ix]
        cs=np.r_[0,np.cumsum(tr.delta)]; vs=np.r_[0,np.cumsum(tr.volume)]
        z['signal_ns']=t; z['trade_epoch']=ep
        for w in WINDOWS:
            lo=np.searchsorted(tt,t-w*10**9,side='right')-1
            ok=valid&(lo>=0)&(ep==tr.epoch.to_numpy()[lo.clip(0)])&(t-tt[ix]<=5e9)&(t-tt[lo.clip(0)]-w*1e9<=5e9)
            delta=pd.Series(cs[ix+1]-cs[lo+1],index=z.index).where(ok)
            move=(z.mid/z.mid.shift(w)-1)*1e4
            ready=(t<=g.available_ns.iloc[-1])&(z.index.to_series().diff().dt.total_seconds().rolling(w).sum()==w)&ok
            # Historical threshold excludes current observation; 10 min trailing, 120 valid seconds minimum.
            for p in (.90,.95,.99,.995):
                threshold=delta.abs().shift(1).rolling(600,min_periods=120).quantile(p)
                extreme=(delta.abs()>=threshold)&(delta.abs()>0)&ready
                for s in (1,-1):
                    for flat in (1,2,3,5):
                        mask=extreme&(delta*s>0)&(move.abs()<=flat)
                        emit(events,z,mask,f'aggression_flat_w{w}_p{p}_f{flat}',s)
                        emit(events,z,mask,f'aggression_flat_reversal_w{w}_p{p}_f{flat}',-s)
                    mask=extreme&(delta*s>0)&(z.obi_20*s<-.3)
                    emit(events,z,mask,f'obi_cvd_conflict_w{w}_p{p}',-s)
            for depth in (5,10,20,50):
                for s,col in ((1,f'ask_{depth}'),(-1,f'bid_{depth}')):
                    prev=z[col].shift(w); reduction=1-z[col]/prev.replace(0,np.nan)
                    for cut in (.3,.5,.7,.9):
                        emit(events,z,ready&(reduction>=cut)&(move.abs()<=3),f'depth_drop_proxy_w{w}_d{depth}_c{cut}',s)
            pressure=z.obi_20.rolling(w,min_periods=w).mean()
            for s in (1,-1):
                emit(events,z,ready&(pressure.shift(w)*s>=.5)&(pressure*s<=.1),f'pressure_exhaustion_w{w}',-s)
        # Time-sampled directional controls, not matched controls.
        for s in (1,-1):
            eligible=z.signal_ns.iloc[120:-1]; chosen=eligible[rng.random(len(eligible))<1/30]
            events.extend((int(t),'random_time',s) for t in chosen)
    return pd.DataFrame(events,columns=['signal_ns','family','side']).drop_duplicates().sort_values('signal_ns')

def emit(events,z,mask,name,side):
    mask=mask.fillna(False); last=-10**30
    for t in z.loc[mask&~mask.shift(fill_value=False),'signal_ns']:
        if t-last>=30e9:events.append((int(t),name+('_long' if side==1 else '_short'),side));last=t

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('reports/orderbook_lab/BTCUSDT'));p.add_argument('--hours',type=int,default=2);p.add_argument('--out',type=Path,default=Path('reports/orderbook_research_v14'));p.add_argument('--fee-bps',type=float,default=5);p.add_argument('--slippage-bps',type=float,default=1);a=p.parse_args()
    d,paths=load(a.root,a.hours); tp=[x.with_name(x.name.replace('features-','trades-')) for x in paths];tr=trades_grid(read(tp)); e=discover(d,tr); e.loc[e.family=='random_time','family']=e.loc[e.family=='random_time','side'].map({1:'random_long',-1:'random_short'})
    a.out.mkdir(parents=True,exist_ok=True);e.to_csv(a.out/'events.csv',index=False)
    # bounded batches; retain aggregate output rather than huge per-event matrix
    summaries=[]
    for family, group in e.groupby('family'):
        r=evaluate(d,group,a.fee_bps,a.slippage_bps,horizons=(5,10,15,30,60,120,180,300,600,900),latencies=(0,250,500,1000,2000));s=summarize(r)
        if not s.empty:s['mean_stress_bps']=s.mean_net_bps-4;summaries.append(s)
    s=pd.concat(summaries,ignore_index=True) if summaries else pd.DataFrame();s.to_csv(a.out/'summary.csv',index=False)
    audit=dict(book_samples=len(d),trade_samples=len(tr),trade_epochs=int(tr.epoch.nunique()),events=len(e),configurations=len(s),fee_bps=a.fee_bps,slippage_bps=a.slippage_bps,stress_extra_roundtrip_bps=4,files=[str(x) for x in paths+tp]);(a.out/'audit.json').write_text(json.dumps(audit,indent=2));print(json.dumps(audit,indent=2));print(s[s.n>=20].nlargest(20,'mean_net_bps').to_string(index=False) if not s.empty else 'No complete outcomes')
if __name__=='__main__':main()

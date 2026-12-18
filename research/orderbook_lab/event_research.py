"""Exploratory causal event study. No order execution."""
import argparse,gzip,json
from pathlib import Path
import numpy as np
import pandas as pd
HORIZONS=(1,3,5,10,15,30,60,90,120,180,240,300)
LATENCIES=(0,100,250,500,1000,2000)

def read(paths):
    for p in paths:
        try:
            with gzip.open(p,'rt') as f:
                for line in f:
                    try: yield json.loads(line)
                    except ValueError: print('Invalid JSON:',p)
        except (EOFError,OSError) as e: print('Partial file:',p,type(e).__name__)

def load(root,hours):
    paths=sorted(root.glob('features-*.jsonl.gz'))[-hours:]
    d=pd.DataFrame(r for r in read(paths) if r.get('status')=='live')
    if d.empty: raise ValueError('No live features')
    d=d.sort_values('available_ns').drop_duplicates('available_ns').reset_index(drop=True)
    d['segment']=(d.session.ne(d.session.shift())|d.available_ns.diff().gt(1e9)).cumsum()
    return d,paths

def discover(d,window=5):
    out=[]
    for _,g in d.groupby('segment'):
        z=g.copy();z.index=pd.to_datetime(z.available_ns,unit='ns',utc=True)
        o=z.obi_20; p=o.rolling(f'{window}s',min_periods=2).mean(); f=(o>0).rolling(f'{window}s',min_periods=2).mean(); c=np.sign(z[['obi_5','obi_10','obi_20','obi_50']]).mean(axis=1)
        ready=z.available_ns-z.available_ns.iloc[0]>=window*1e9
        for name,mask,side in [('pressure_long',(p>=.4)&(f>=.8)&(c>=.5),1),('pressure_short',(p<=-.4)&(f<=.2)&(c<=-.5),-1),('flip_long',(p>=.2)&(p.shift()<.2),1),('flip_short',(p<=-.2)&(p.shift()>-.2),-1),('consensus_long',(c==1)&(p>=.2),1),('consensus_short',(c==-1)&(p<=-.2),-1)]:
            mask=mask&ready; starts=z[mask&~mask.shift(fill_value=False)]
            last=-10**30
            for t in starts.available_ns:
                if t-last>=30e9:out.append((int(t),name,side));last=t
    return pd.DataFrame(out,columns=['signal_ns','family','side']).sort_values('signal_ns')

def evaluate(d,events,fee_bps=5,slippage_bps=1,horizons=HORIZONS,latencies=LATENCIES):
    ts=d.available_ns.to_numpy(dtype='int64'); bid=d.bid.to_numpy();ask=d.ask.to_numpy();seg=d.segment.to_numpy();rows=[]
    for e in events.itertuples(index=False):
        origin=np.searchsorted(ts,e.signal_ns)
        for latency in latencies:
            i=np.searchsorted(ts,e.signal_ns+latency*1000000)
            if i>=len(ts) or seg[i]!=seg[origin] or ts[i]-(e.signal_ns+latency*1000000)>500e6:continue
            entry=ask[i] if e.side==1 else bid[i]
            for h in horizons:
                j=np.searchsorted(ts,ts[i]+h*1000000000)
                if j>=len(ts) or seg[j]!=seg[i] or ts[j]-(ts[i]+h*1000000000)>500e6:continue
                exits=bid[i:j+1] if e.side==1 else ask[i:j+1]
                gross=e.side*(exits/entry-1)*10000; net=gross-2*(fee_bps+slippage_bps)
                rows.append((e.signal_ns,e.family,e.side,latency,h,int(ts[i]),int(ts[j]),gross[-1],net[-1],net.max(),net.min()))
    return pd.DataFrame(rows,columns=['signal_ns','family','side','latency_ms','horizon_s','entry_ns','exit_ns','gross_bps','net_bps','mfe_net_bps','mae_net_bps'])

def summarize(r):
    if r.empty:return pd.DataFrame()
    return r.groupby(['family','latency_ms','horizon_s']).agg(n=('net_bps','size'),mean_net_bps=('net_bps','mean'),median_net_bps=('net_bps','median'),win_rate=('net_bps',lambda x:(x>0).mean()),direction_rate=('gross_bps',lambda x:(x>0).mean()),mfe=('mfe_net_bps','mean'),mae=('mae_net_bps','mean')).reset_index()

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('reports/orderbook_lab/BTCUSDT'));p.add_argument('--hours',type=int,default=2);p.add_argument('--fee-bps',type=float,default=5);p.add_argument('--slippage-bps',type=float,default=1);p.add_argument('--out',type=Path,default=Path('reports/orderbook_research_v13'));a=p.parse_args();d,paths=load(a.root,a.hours);e=discover(d);r=evaluate(d,e,a.fee_bps,a.slippage_bps);s=summarize(r);a.out.mkdir(parents=True,exist_ok=True)
    for name,x in [('events',e),('outcomes',r),('summary',s)]:x.to_csv(a.out/f'{name}.csv',index=False)
    meta=dict(samples=len(d),segments=int(d.segment.nunique()),events=len(e),outcomes=len(r),files=[str(x) for x in paths],fee_bps_per_side=a.fee_bps,slippage_bps_per_side=a.slippage_bps,first_ns=int(d.available_ns.min()),last_ns=int(d.available_ns.max()));(a.out/'audit.json').write_text(json.dumps(meta,indent=2));print(json.dumps(meta,indent=2));print(s[(s.latency_ms==500)&(s.horizon_s==60)].to_string(index=False) if not s.empty else 'No complete outcomes')
if __name__=='__main__':main()

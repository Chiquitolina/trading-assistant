"""Offline exploratory V1.10 runner. Requires existing V1.6 and V1.3 modules."""
import argparse, json
from pathlib import Path
from .visual_replay import rows, reconstruct
from .event_research import load, evaluate, summarize
from .interaction_memory import detect

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--hours',type=int,default=2)
    p.add_argument('--root',type=Path,default=Path('reports/orderbook_lab/BTCUSDT'))
    p.add_argument('--out',type=Path,default=Path('reports/orderbook_research_v110'))
    p.add_argument('--memory-seconds',type=float,default=20)
    a=p.parse_args()
    if a.hours<1: p.error('--hours must be positive')
    d,paths=load(a.root,a.hours)
    start=int(d.available_ns.min()); end=int(d.available_ns.max())
    import pandas as pd
    raw=[x for x in sorted(a.root.glob('raw-*.jsonl.gz'))
         if pd.to_datetime(x.name[4:15],format='%Y%m%d-%H',utc=True).value<=end]
    trades=[x.with_name(x.name.replace('raw-','trades-')) for x in raw]
    frames,tape,_,gaps=reconstruct(rows(raw),rows(trades),start,end,1,2)
    e=detect(frames,tape,gaps,memory_seconds=a.memory_seconds)
    signals=e[e.family!=''].copy()
    r=evaluate(d,signals,horizons=(15,30,60,120,180,300,600,900),latencies=(500,1000))
    s=summarize(r)
    if not s.empty: s['mean_stress_bps']=s.mean_net_bps-4
    a.out.mkdir(parents=True,exist_ok=True)
    for name,df in [('events',e),('signals',signals),('outcomes',r),('summary',s)]:
        df.to_csv(a.out/(name+'.csv'),index=False)
    audit=dict(frames=len(frames),observed_gap_markers=len(gaps),
               stages={str(k):int(v) for k,v in e.stage.value_counts().items()},
               signals=len(signals),outcomes=len(r),memory_seconds=a.memory_seconds,
               caveat='Sampled combined-side bins; refill proxy; partial gzip may be omitted')
    (a.out/'audit.json').write_text(json.dumps(audit,indent=2))
    print(json.dumps(audit,indent=2))
    if not s.empty: print(s[s.latency_ms.eq(500)].to_string(index=False))
if __name__=='__main__': main()

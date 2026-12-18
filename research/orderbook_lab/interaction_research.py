import argparse,json
from pathlib import Path
import pandas as pd
from .visual_replay import rows,reconstruct
from .interaction import detect
from .event_research import load,evaluate,summarize

def main():
    p=argparse.ArgumentParser();p.add_argument('--hours',type=int,default=2);p.add_argument('--root',type=Path,default=Path('reports/orderbook_lab/BTCUSDT'));p.add_argument('--out',type=Path,default=Path('reports/orderbook_research_v19'));a=p.parse_args()
    d,paths=load(a.root,a.hours); raw=sorted(a.root.glob('raw-*.jsonl.gz')); start=int(d.available_ns.min());end=int(d.available_ns.max()); raw=[r for r in raw if pd.to_datetime(r.name[4:15],format='%Y%m%d-%H',utc=True).value<=end]; trades=[r.with_name(r.name.replace('raw-','trades-')) for r in raw]; frames,tape,_,gaps=reconstruct(rows(raw),rows(trades),start,end,1,2); e=detect(frames,tape,gaps); signals=e[e.family!=''].copy(); signals['family']=signals.family+'_'+signals.side.map({1:'long',-1:'short'}); r=evaluate(d,signals,horizons=(15,30,60,120,180,300,600,900),latencies=(500,1000)); s=summarize(r)
    if not s.empty:s['mean_stress_bps']=s.mean_net_bps-4
    a.out.mkdir(parents=True,exist_ok=True)
    for name,x in [('events',e),('signals',signals),('outcomes',r),('summary',s)]:x.to_csv(a.out/f'{name}.csv',index=False)
    audit=dict(frames=len(frames),gaps=len(gaps),signals=len(signals),outcomes=len(r),stages=e.stage.value_counts().to_dict());(a.out/'audit.json').write_text(json.dumps(audit,indent=2));print(audit);print(s.to_string(index=False))
if __name__=='__main__':main()

"""Offline read-only V351 runner; no production writes. One marketwide slot per policy."""
import argparse,csv,json,hashlib
from pathlib import Path
from dataclasses import asdict
from collections import Counter
from engine.live.data.rsi_market_history_v351 import load_symbol,FIELDS,SOURCE,STEP
from engine.live.data.rsi_extreme_short_v1 import Bar,Detector,Rules,POLICIES,simulate

def run(dataset,out,rules=Rules(),symbols=None):
    dataset=Path(dataset); out=Path(out)
    plan=json.loads((dataset/'plan.json').read_text()); syms=sorted(symbols or plan['symbols'])
    if not syms or len(syms)!=len(set(syms)) or not set(syms)<=set(plan['symbols']) or plan['source']!=SOURCE or tuple(plan['fields'])!=FIELDS or plan['period']!=6 or (dataset/'.fetch.lock').exists(): raise ValueError('Invalid dataset or selection')
    origin=plan['origin_ms']; a=(plan['start_ms']-origin)//STEP; b=(plan['end_ms']-origin)//STEP
    events=[]; outcomes={p.name:[] for p in POLICIES}; hashes={}; coverage={}
    for s in syms:
        grid,meta=load_symbol(dataset,plan,s); hashes[s]=meta['sha256']; coverage[s]=meta['status']; d=Detector(rules)
        if meta['status']!='COMPLETE': raise ValueError('Partial dataset: '+s)
        for i,row in enumerate(grid):
            bar=Bar(origin+(i+1)*STEP,*map(float,row[:4]),float(row[6]))
            for event in d.step(bar):
                if not a<=i<b: continue
                e=dict(symbol=s,signal_i=i,**event); events.append(e)
                for p in POLICIES:
                    if p.trigger==e['kind']: outcomes[p.name].append(dict(symbol=s,signal_i=i,episode_ms=e['episode_ms'],**simulate(grid,i,p,b)))
    if (dataset/'.fetch.lock').exists(): raise ValueError('Dataset being changed')
    def save(name,rows):
        keys=sorted(set().union(*(r.keys() for r in rows))) if rows else ['symbol','signal_i']
        with (out/name).open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=keys); w.writeheader(); w.writerows(rows)
    out.mkdir(parents=True,exist_ok=False); save('signals.csv',events); summary={}
    for name,rows in outcomes.items():
        rows.sort(key=lambda r:(r['signal_i'],r['symbol'])); busy=-1; selected=[]; skipped=0
        for row in rows:
            if row['signal_i']<=busy: skipped+=1; continue
            selected.append(row); busy=row['end_i']
            if row['status'].startswith('CENSORED'): break # cannot assert slot released after unknown outcome
        net=[r['net_pct'] for r in selected if 'net_pct' in r]; gains=sum(x for x in net if x>0); losses=-sum(x for x in net if x<0)
        summary[name]=dict(opportunities=len(rows),selected=len(selected),slot_skipped=skipped,unprocessed_after_censor=len(rows)-len(selected)-skipped,states=dict(Counter(r['status'] for r in selected)),resolved=len(net),sum_net_pct_fixed_notional=sum(net),mean_net_pct=sum(net)/len(net) if net else None,profit_factor=gains/losses if losses else None)
        save(name+'_all.csv',rows); save(name+'_one_slot.csv',selected)
    result=dict(version='EXTREME_SHORT_V1',mode='EXPLORATORY_OHLC_NOT_REAL_FILLS',rules=asdict(rules),policies=[asdict(p) for p in POLICIES],symbols=len(syms),coverage=coverage,start_ms=plan['start_ms'],end_ms=plan['end_ms'],dataset_sha256=hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest(),signals=dict(Counter(e['kind'] for e in events)),families=dict(Counter(e['family'] for e in events if e['kind']=='FORMATION')),results=summary)
    (out/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False)); return result

def main():
    p=argparse.ArgumentParser(); p.add_argument('--dataset',required=True); p.add_argument('--output',required=True); p.add_argument('--symbols',nargs='+'); p.add_argument('--extreme',type=float,default=97.); p.add_argument('--floor',type=float,default=95.); args=p.parse_args(); print(json.dumps(run(args.dataset,args.output,rules=Rules(extreme=args.extreme,floor=args.floor),symbols=args.symbols),indent=2))
if __name__=='__main__': main()

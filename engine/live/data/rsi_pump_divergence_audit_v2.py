"""V351 offline runner, immutable result directory, no Redis or order API."""
import argparse,csv,hashlib,json
from pathlib import Path
from collections import Counter,defaultdict
from dataclasses import asdict
from bisect import bisect_right
import numpy as np
from engine.live.data.rsi_market_history_v351 import load_symbol,FIELDS,SOURCE,STEP
from engine.live.data.rsi_pump_divergence_v2 import Rules,TFS,LEGACY_TFS,HORIZONS,HIGHER_HORIZONS,HIGHER_WARMUP,TARGETS,aggregate,scan,excursions
from engine.live.data.rsi_dump_divergence_v23 import scan_long,excursions_long
VERSION='PUMP_DIVERGENCE_V2'
MODE='EXPLORATORY_SIGNAL_EXCURSIONS_NO_FILLS'
TRADE_STAGES=('FORMATION','CONFIRM_1','CONFIRM_2','REJECTION')

def digest(plan,hashes):
    return hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()

def write_csv(path,rows,empty_fields):
    fields=sorted(set().union(*(r.keys() for r in rows))) if rows else empty_fields
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def event_id(s,e):
    return ("LONG:" if e.get("direction")=="LONG" else "") + f"{s}:{e['tf']}:{e['h1_ms']}:{e['h2_ms']}:{e['stage']}:{e['close_ms']}"

def annotate(s,events,grid,plan):
    one=sorted(e['close_ms'] for e in events if e['tf']==1 and e['stage']=='FORMATION')
    origin=plan['origin_ms']
    for e in events:
        e['symbol']=s;e['event_id']=event_id(s,e)
        ts=e['close_ms'];k=(ts-origin)//STEP-1
        e['rsi_1m_at_signal']=float(grid[k,6]) if 0<=k<len(grid) and np.isfinite(grid[k,6]) else None
        e['rsi_1m_delta']=float(grid[k,6]-grid[k-1,6]) if k>0 and np.isfinite(grid[k-1:k+1,6]).all() else None
        j=bisect_right(one,ts)-1
        e['prior_1m_formation_age_min']=(ts-one[j])//STEP if j>=0 else None
        e['confluence_1m_5min']=bool(e['tf']>1 and j>=0 and ts-one[j]<=5*STEP)
    return events

def run(dataset,out,rules=Rules(),symbols=None,tfs=LEGACY_TFS,direction="SHORT"):
    if direction not in ("SHORT","LONG"):raise ValueError("Invalid direction")
    detect,measure=(scan_long,excursions_long) if direction=="LONG" else (scan,excursions)
    dataset,out=Path(dataset),Path(out);plan=json.loads((dataset/'plan.json').read_text());syms=sorted(symbols or plan['symbols'])
    if not syms or len(syms)!=len(set(syms)) or not set(syms)<=set(plan['symbols']) or plan['source']!=SOURCE or tuple(plan['fields'])!=FIELDS or plan['period']!=6 or (dataset/'.fetch.lock').exists(): raise ValueError('Invalid dataset/selection')
    if not tfs or len(set(tfs))!=len(tfs) or not set(tfs)<=set(TFS): raise ValueError('Invalid TFs')
    if out.exists(): raise FileExistsError(out)
    events=[];outcomes=[];hashes={};counts=Counter();groups=defaultdict(list)
    for num,s in enumerate(syms,1):
        grid,meta=load_symbol(dataset,plan,s);hashes[s]=meta['sha256']
        if meta['status']!='COMPLETE': raise ValueError('Partial data: '+s)
        ev=[]
        for tf in sorted(set(tfs)|{1}):
            a,t=aggregate(grid,plan['origin_ms'],tf);ev.extend(detect(a,t,tf,rules))
        for e in annotate(s,ev,grid,plan):
            if e['tf'] not in tfs or not plan['start_ms']<e['close_ms']<=plan['end_ms']:continue
            events.append(e);counts[(e['tf'],e['stage'])]+=1
            if e['stage'] not in TRADE_STAGES: continue
            for delay in (0,1):
                for row in measure(grid,plan['origin_ms'],e['close_ms'],plan['end_ms'],delay,HORIZONS+(HIGHER_HORIZONS if e['tf']>15 else ())):
                    row.update(event_id=e['event_id'],symbol=s,tf=e['tf'],stage=e['stage'],signal_close_ms=e['close_ms']);outcomes.append(row)
                    groups[(e['tf'],e['stage'],delay,row['horizon_min'])].append(row)
        if num%25==0 or num==len(syms): print(f'PUMP_V2 {num}/{len(syms)} events={len(events)}',flush=True)
    if (dataset/'.fetch.lock').exists(): raise ValueError('Dataset being changed')
    summary=[]
    for (tf,stage,delay,horizon),rows in sorted(groups.items()):
        valid=[x for x in rows if x['status']=='OK'];n=len(valid)
        row=dict(tf=tf,stage=stage,delay_bars=delay,horizon_min=horizon,total=len(rows),evaluable=n,censored=len(rows)-n)
        for k in ('mfe_pct','mae_pct','return_pct'):row['median_'+k]=float(np.median([x[k] for x in valid])) if n else None
        for x in TARGETS:row[f'hit_{x:g}_pct']=100*sum(y['mfe_pct']>=x for y in valid)/n if n else None
        summary.append(row)
    result=dict(version=VERSION,mode=MODE,rules=asdict(rules),tfs=list(tfs),higher_tf_warmup_bars=HIGHER_WARMUP if any(x>15 for x in tfs) else None,higher_tf_base_minutes={str(x):max(1,60//x)*x for x in tfs if x>15},symbols=syms,start_ms=plan['start_ms'],end_ms=plan['end_ms'],dataset_sha256=digest(plan,hashes),event_count=len(events),outcome_count=len(outcomes),counts=[dict(tf=tf,stage=stage,count=n) for (tf,stage),n in sorted(counts.items())])
    if direction=="LONG":
        result.update(direction="LONG",rsi_l1_max=100-rules.extreme,field_semantics="h1/h2=L1/L2; pump_pct=dump magnitude; extension_pct=lower-low magnitude")
    out.mkdir(parents=True,exist_ok=False)
    write_csv(out/'signals.csv',events,['event_id','symbol','tf','stage','close_ms'])
    write_csv(out/'excursions.csv',outcomes,['event_id','delay_bars','horizon_min','status'])
    write_csv(out/'cohorts.csv',summary,['tf','stage','delay_bars','horizon_min','evaluable'])
    (out/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8');return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--dataset',required=True);p.add_argument('--output',required=True);p.add_argument('--symbols',nargs='+');p.add_argument('--tfs',nargs='+',type=int,default=list(LEGACY_TFS));p.add_argument('--direction',choices=['SHORT','LONG'],default='SHORT');p.add_argument('--rsi-max',type=float);p.add_argument('--extreme',type=float,default=85);p.add_argument('--pump',type=float,default=2);p.add_argument('--delta',type=float,default=3);a=p.parse_args();
    if a.rsi_max is not None and (a.direction!="LONG" or not 0<=a.rsi_max<=50):p.error("--rsi-max requires LONG and 0..50")
    r=run(a.dataset,a.output,Rules(extreme=100-a.rsi_max if a.rsi_max is not None else a.extreme,pump=a.pump,delta=a.delta),a.symbols,a.tfs,a.direction);print(json.dumps({k:v for k,v in r.items() if k!='symbols'},indent=2))
if __name__=='__main__':main()

"""Offline resumable enrichment of immutable UQ V1/HTF parents. No exchange access."""
import argparse, fcntl, json, os, shutil, tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_volume_v13 as vol
from engine.live.data.quant_features_geometry_v12 import enrich,select_cohort,PROFILES,evaluate,stats
from engine.live.data.quant_features_geometry_audit_v12 import parent,read_event,sha
from engine.live.data.rsi_market_history_v351 import load_symbol
RESERVE=5*1024**3

def atomic_json(path,obj):
    t=path.with_name(path.name+'.tmp');t.write_text(json.dumps(obj,indent=2,allow_nan=False,ensure_ascii=False));os.replace(t,path)

def checkpoint(out,run,s,symbol,e):
    p=out/'features'/run.name/(symbol+'.csv.gz');m=p.with_suffix('.json');p.parent.mkdir(parents=True,exist_ok=True)
    ds=Path(s['dataset']);dplan=json.loads((ds/'plan.json').read_text());grid,meta=load_symbol(ds,dplan,symbol)
    if meta['sha256']!=s['source_hashes'][symbol]:raise ValueError('Dataset hash mismatch '+symbol)
    expected=dict(event_sha256=s['file_hashes'][f'events/{symbol}.csv.gz'],source_sha256=meta['sha256'],formations=int(e.stage.eq('FORMATION').sum()))
    if p.exists() and m.exists():
        c=json.loads(m.read_text())
        if all(c.get(k)==v for k,v in expected.items()) and c.get('sha256')==sha(p):
            f=pd.read_csv(p)
            if len(f)==expected['formations']:return f,True,c
        raise ValueError('Invalid checkpoint '+str(p))
    if shutil.disk_usage(out).free<RESERVE:raise RuntimeError('Disk reserve below 5 GiB; resume later')
    f=vol.build_features(e,grid,dplan['origin_ms']);tmp=p.with_name(p.name+'.tmp');f.to_csv(tmp,index=False,compression='gzip');os.replace(tmp,p)
    c=dict(expected,sha256=sha(p));atomic_json(m,c);return f,False,c

def matrix(e,s,profile,run):
    for (tf,direction,stage),g in e.groupby(['tf','direction','stage'],sort=True):
        for dimension,bucket,x in vol.volume_groups(g):
            for h in s['horizons']:
                row=dict(run=run,profile=profile,tf=int(tf),direction=direction,stage=stage,dimension=dimension,bucket=bucket,horizon_min=int(h))
                for split,lo,hi in [('dev',s['calibration_end_ms'],s['development_end_ms']),('check',s['development_end_ms'],s['end_ms'])]:
                    a,b=evaluate(x,h,lo,hi);row.update({split+'_'+k:v for k,v in stats(a,b,h).items()})
                yield row

def run_audit(runs,out,plan_only=False):
    parents=[parent(x) for x in runs];out=Path(out).resolve()
    if len({r.name for r,_,_ in parents})!=len(parents):raise ValueError('Duplicate run names')
    for r,s,_ in parents:
        d=Path(s['dataset']).resolve()
        for x in (r,d):
            if out==x or out in x.parents or x in out.parents:raise ValueError('Output overlaps parent')
    plan=dict(version=vol.VERSION,parents=[dict(name=r.name,path=str(r),summary_sha256=h,dataset_sha256=s['dataset_sha256'],tfs=s['tfs']) for r,s,h in parents],
              profiles=list(PROFILES),reference_bars=vol.REF_BARS,baseline='mean quote volume of 20 closed TF bars strictly before base',
              legs='base..H1; H1+1..valley; valley+1..H2 inclusive; whole candle volume',selection='V1.2 fixed cohort; no replacement; POST inside split',
              code_hashes={x.name:sha(x) for x in [Path(__file__),Path(vol.__file__),Path(__import__('engine.live.data.quant_features_geometry_v12',fromlist=['']).__file__),Path(__import__('engine.live.data.rsi_pump_divergence_v2',fromlist=['']).__file__),Path(__import__('engine.live.data.quant_features_geometry_audit_v12',fromlist=['']).__file__),Path(__import__('engine.live.data.rsi_market_history_v351',fromlist=['']).__file__)]})
    if plan_only:print(json.dumps(plan,indent=2));return plan
    out.mkdir(parents=True,exist_ok=True)
    with (out/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pp=out/'plan.json'
        if pp.exists() and json.loads(pp.read_text())!=plan:raise ValueError('Plan changed: use a new output')
        if not pp.exists():
            if any(x.name!='.lock' for x in out.iterdir()):raise ValueError('Unrecognized output')
            atomic_json(pp,plan)
        if (out/'summary.json').exists():
            summary=json.loads((out/'summary.json').read_text())
            if summary.get('phase')!='COMPLETE' or any(summary.get(k)!=v for k,v in plan.items()):raise ValueError('Invalid completed manifest')
            if any(sha(out/name)!=expected for name,expected in summary['file_hashes'].items()):raise ValueError('Completed output hash mismatch')
            (out/'RUNNING').unlink(missing_ok=True);print('UQ_VOLUME_ALREADY_COMPLETE',flush=True);return summary
        (out/'RUNNING').touch();coverage=[];rows=[];hashes={};counts={}
        for r,s,h in parents:
            parts={p:[] for p in PROFILES};total=0
            for i,symbol in enumerate(s['symbols'],1):
                e=read_event(r,s,symbol);f,resumed,c=checkpoint(out,r,s,symbol,e);total+=len(f)
                hashes[f'features/{r.name}/{symbol}.csv.gz']=c['sha256']
                count=f[vol.STATUS].value_counts().to_dict()
                for key,n in count.items():counts[key]=counts.get(key,0)+int(n)
                coverage.append(dict(run=r.name,symbol=symbol,formations=len(f),**{k:int(v) for k,v in count.items()}))
                if len(e):
                    e=vol.join_features(enrich(e),f)
                    cols=['symbol','tf','direction','stage','close_ms','entry_ms','pullback_impulse_pct',*vol.BINS.keys(),'impulse2_vs_impulse1_volume',*[f'{k}_{h}' for h in s['horizons'] for k in ('return','mfe','mae')]]
                    for profile in PROFILES:
                        g=select_cohort(e,profile)
                        if len(g):parts[profile].append(g[list(dict.fromkeys(cols))])
                if i%10==0 or i==len(s['symbols']):print(f'UQ_VOLUME {r.name} {i}/{len(s["symbols"])} formations={total} resumed={resumed}',flush=True)
            if total!=s['formation_pairs'] or sha(r/'summary.json')!=h:raise ValueError('Parent count/hash changed')
            for profile in PROFILES:
                p=parts.pop(profile)
                if p:rows.extend(matrix(pd.concat(p,ignore_index=True),s,profile,r.name))
                print('UQ_VOLUME_MATRIX',r.name,profile,len(rows),flush=True)
        if shutil.disk_usage(out).free<RESERVE:raise RuntimeError('Disk reserve below 5 GiB')
        for name,frame in [('volume_matrix.csv',pd.DataFrame(rows)),('coverage.csv',pd.DataFrame(coverage))]:
            tmp=out/(name+'.tmp');frame.to_csv(tmp,index=False);os.replace(tmp,out/name);hashes[name]=sha(out/name)
        summary=dict(plan,phase='COMPLETE',formation_pairs=sum(counts.values()),volume_status_counts=counts,matrix_rows=len(rows),file_hashes=hashes)
        atomic_json(out/'summary.json',summary);(out/'RUNNING').unlink()
        print('UQ_VOLUME_COMPLETE',json.dumps({k:summary[k] for k in ('phase','formation_pairs','volume_status_counts','matrix_rows')}),flush=True);return summary

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True,nargs='+');p.add_argument('--output',required=True);p.add_argument('--plan',action='store_true');a=p.parse_args();run_audit(a.run,a.output,a.plan)
if __name__=='__main__':main()

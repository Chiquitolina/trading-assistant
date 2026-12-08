"""Resumable offline UQ Order Flow. Frozen archive availability, no downloads."""
import argparse,fcntl,json,os,shutil,re
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
from engine.live.data import quant_features_orderflow_v14 as flow
from engine.live.data.quant_features_footprint_v13 import paths,verify,dayms,daystr,DAY
from engine.live.data.quant_features_geometry_audit_v12 import parent,read_event,sha
from engine.live.data.quant_features_geometry_v12 import enrich,select_cohort,PROFILES,evaluate,stats
from engine.live.data.quant_features_volume_v13 import KEYS
from engine.live.data.rsi_market_history_v351 import load_symbol


def atomic_json(p,obj):
    tmp=p.with_name(p.name+'.tmp');tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False));os.replace(tmp,p)

def safe_write(p,writer,reserve):
    p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+'.tmp')
    if shutil.disk_usage(p.parent).free<reserve:raise RuntimeError('PAUSED_LOW_DISK before '+str(p))
    try:
        writer(tmp)
        if shutil.disk_usage(p.parent).free<reserve:raise RuntimeError('PAUSED_LOW_DISK after temporary output '+str(p))
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)

def archive_snapshot(root,symbols,days):
    result={}
    for symbol in symbols:
        result[symbol]={}
        for day in days:
            p,c=paths(root,symbol,day)
            if not p.is_file() or not c.is_file():result[symbol][day]=None;continue
            fields=c.read_text().strip().split()
            if len(fields)!=2 or not re.fullmatch('[0-9a-fA-F]{64}',fields[0]) or fields[1].lstrip('*')!=p.name:raise ValueError('Bad checksum metadata '+str(c))
            result[symbol][day]=fields[0].lower()
    return result

def matrix(g,s,profile,run,start,end):
    rows=[]
    for (tf,direction,stage),x in g.groupby(['tf','direction','stage'],sort=True):
        # fixed cohort selection done BEFORE restricting date or flow coverage
        x=x[x.close_ms.gt(start)&x.close_ms.le(end)]
        if x.empty:continue
        for dimension,bucket,a in flow.groups(x):
            if a.empty:continue
            for h in s['horizons']:
                row=dict(run=run,profile=profile,tf=int(tf),direction=direction,stage=stage,dimension=dimension,bucket=bucket,horizon_min=int(h))
                for split,l,r in [('dev',s['calibration_end_ms'],s['development_end_ms']),('check',s['development_end_ms'],s['end_ms'])]:
                    lo=max(l,start);hi=min(r,end);sel,ev=evaluate(a,h,lo,hi);row.update({split+'_'+k:v for k,v in stats(sel,ev,h).items()})
                rows.append(row)
    return rows

def run_audit(runs,root,out,start_day,end_day,symbols=None,allow_partial=False,plan_only=False,reserve_gib=5):
    parents=[parent(x) for x in runs];root=Path(root).resolve();out=Path(out).resolve();start=dayms(start_day);end=dayms(end_day)+DAY
    if not 0<end-start<=180*DAY or reserve_gib<1:raise ValueError('Range 1–180 days; reserve >=1 GiB')
    if len({r.name for r,_,_ in parents})!=len(parents):raise ValueError('Duplicate run names')
    dataset=Path(parents[0][1]['dataset']).resolve();ds=json.loads((dataset/'plan.json').read_text());base=parents[0][1]
    for r,s,h in parents:
        if Path(s['dataset']).resolve()!=dataset or s['dataset_sha256']!=base['dataset_sha256']:raise ValueError('Different datasets')
        if any(s['source_hashes'][k]!=base['source_hashes'].get(k) for k in s['symbols']):raise ValueError('Different source hashes')
    for p in [dataset,root,*[r for r,_,_ in parents]]:
        if p==out or p in out.parents or out in p.parents:raise ValueError('Output overlaps input')
    syms=sorted(set(base['symbols'] if symbols is None else symbols))
    if not syms or any(not set(syms)<=set(s['symbols']) for _,s,_ in parents):raise ValueError('Symbols not in all parents')
    if start<ds['origin_ms'] or end>ds['end_ms']:raise ValueError('Flow period outside source candles')
    tfs=sorted({int(tf) for _,s,_ in parents for tf in s['tfs']});days=[daystr(d) for d in range(start,end,DAY)]
    code_dir=Path(__file__).parent
    modules=['quant_features_orderflow_v14.py','quant_features_orderflow_audit_v14.py','quant_features_footprint_v13.py','quant_features_geometry_v12.py','quant_features_geometry_audit_v12.py','quant_features_volume_v13.py','rsi_pump_divergence_v2.py','rsi_market_history_v351.py']
    static=dict(version=flow.VERSION,parents=[dict(name=r.name,path=str(r),summary_sha256=h) for r,s,h in parents],dataset=str(dataset),dataset_sha256=base['dataset_sha256'],root=str(root),symbols=syms,tfs=tfs,start=start_day,end=end_day,start_ms=start,end_ms=end,levels=flow.LEVELS,tolerance=flow.TOL,allow_partial=allow_partial,code_hashes={k:sha(code_dir/k) for k in modules})
    if (out/'plan.json').exists():
        plan=json.loads((out/'plan.json').read_text())
        if any(plan.get(k)!=v for k,v in static.items()):raise ValueError('Frozen plan differs; use a new output directory')
    else:plan=dict(static,archives=archive_snapshot(root,syms,days))
    missing=sum(v is None for a in plan['archives'].values() for v in a.values());planned=len(syms)*len(days)
    print('UQ_FLOW_PLAN',json.dumps(dict(symbols=len(syms),tfs=tfs,planned=planned,present=planned-missing,missing=missing,allow_partial=allow_partial,start=start_day,end=end_day),ensure_ascii=False),flush=True)
    if plan_only:return plan
    if missing and not allow_partial:raise ValueError('Missing archives; wait for download or explicitly --allow-partial')
    reserve=int(reserve_gib*1024**3);out.mkdir(parents=True,exist_ok=True)
    with (out/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (out/'plan.json').exists() and json.loads((out/'plan.json').read_text())!=plan:raise ValueError('Concurrent plan change')
        if (out/'summary.json').exists() and not (out/'RUNNING').exists():
            result=json.loads((out/'summary.json').read_text())
            if result['plan_sha256']!=sha(out/'plan.json') or any(sha(out/k)!=v for k,v in result['file_hashes'].items()):raise ValueError('Completed run corrupt')
            print('UQ_FLOW_ALREADY_COMPLETE');return result
        if not (out/'plan.json').exists():atomic_json(out/'plan.json',plan)
        (out/'RUNNING').touch();ph=sha(out/'plan.json');hashes={};coverage=[];counts=Counter();barcov=[]
        for i,symbol in enumerate(syms,1):
            ck=out/'checkpoints'/(symbol+'.json');fp=out/'bars'/(symbol+'.npz');files=[fp,*[out/'features'/r.name/(symbol+'.csv.gz') for r,_,_ in parents]]
            if ck.exists():
                c=json.loads(ck.read_text())
                if c['plan_sha256']!=ph or set(c['hashes'])!={str(p.relative_to(out)) for p in files} or any(sha(out/k)!=v for k,v in c['hashes'].items()):raise ValueError('Invalid checkpoint '+symbol)
                resumed=True
            else:
                if shutil.disk_usage(out).free<reserve:raise RuntimeError('PAUSED_LOW_DISK')
                grid,meta=load_symbol(dataset,ds,symbol)
                if meta['sha256']!=base['source_hashes'][symbol]:raise ValueError('Source hash mismatch '+symbol)
                fs=flow.reconstruct(grid,ds['origin_ms'],tfs,root,symbol,plan['archives'][symbol],start,end)
                def write_npz(p):
                    with p.open('wb') as f:np.savez_compressed(f,**{str(tf):x.to_numpy(dtype=float) for tf,x in fs.items()})
                safe_write(fp,write_npz,reserve);cov=[]
                for (r,s,_),p in zip(parents,files[1:]):
                    e=read_event(r,s,symbol);f=flow.build_features(e,fs);safe_write(p,lambda tmp:f.to_csv(tmp,index=False,compression='gzip'),reserve)
                    cov.append(dict(run=r.name,symbol=symbol,formations=len(f),counts={str(k):int(v) for k,v in f[flow.STATUS].value_counts().items()}))
                bc=[dict(symbol=symbol,tf=tf,bars=len(x),valid=int(x.valid.sum())) for tf,x in fs.items()]
                c=dict(plan_sha256=ph,hashes={str(p.relative_to(out)):sha(p) for p in files},coverage=cov,bar_coverage=bc);ck.parent.mkdir(parents=True,exist_ok=True);atomic_json(ck,c);resumed=False
            hashes.update(c['hashes']);coverage.extend(c['coverage']);barcov.extend(c['bar_coverage']);
            for r in c['coverage']:counts.update(r['counts'])
            print(f'UQ_FLOW {i}/{len(syms)} {symbol} resumed={resumed} OK={counts["OK"]}',flush=True)
        rows=[]
        for r,s,h in parents:
            if sha(r/'summary.json')!=h:raise ValueError('Parent changed')
            for profile in PROFILES:
                parts=[]
                for symbol in syms:
                    e=select_cohort(enrich(read_event(r,s,symbol)),profile)
                    if e.empty:continue
                    p=out/'features'/r.name/(symbol+'.csv.gz');f=pd.read_csv(p);e=e.merge(f,on=KEYS,validate='many_to_one',how='left',indicator=True)
                    if not e._merge.eq('both').all():raise ValueError('Missing feature identity '+symbol)
                    cols=['symbol','tf','direction','stage','close_ms','entry_ms',flow.STATUS,'pullback_impulse_pct',*flow.BINS.keys(),'cvd_extreme_confirm','mechanism_exhaustion','mechanism_capitulation','mechanism_pressure','mechanism_absorption_proxy',*[f'{k}_{hh}' for hh in s['horizons'] for k in ('return','mfe','mae')]]
                    parts.append(e[list(dict.fromkeys(cols))])
                if parts:rows.extend(matrix(pd.concat(parts,ignore_index=True),s,profile,r.name,start,end))
                print('UQ_FLOW_MATRIX',r.name,profile,len(rows),flush=True)
        flat=[{**{k:v for k,v in x.items() if k!='counts'},**x['counts']} for x in coverage]
        for name,f in [('coverage.csv',pd.DataFrame(flat).fillna(0)),('bar_coverage.csv',pd.DataFrame(barcov)),('orderflow_matrix.csv',pd.DataFrame(rows))]:
            safe_write(out/name,lambda p:f.to_csv(p,index=False),reserve);hashes[name]=sha(out/name)
        result=dict(**static,phase='COMPLETE',plan_sha256=ph,planned_archives=planned,available_archives=planned-missing,formation_pairs=sum(counts.values()),flow_status_counts=dict(counts),matrix_rows=len(rows),file_hashes=hashes)
        atomic_json(out/'summary.json',result);(out/'RUNNING').unlink();print('UQ_FLOW_COMPLETE',json.dumps({k:result[k] for k in ('phase','formation_pairs','flow_status_counts','matrix_rows')}),flush=True);return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',nargs='+',required=True);p.add_argument('--footprint-root',required=True);p.add_argument('--output',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--symbols',nargs='+');p.add_argument('--allow-partial',action='store_true');p.add_argument('--plan',action='store_true');p.add_argument('--reserve-gib',type=float,default=5);a=p.parse_args();run_audit(a.run,a.footprint_root,a.output,a.start,a.end,a.symbols,a.allow_partial,a.plan,a.reserve_gib)
if __name__=='__main__':main()

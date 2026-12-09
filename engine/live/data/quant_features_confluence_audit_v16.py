"""Resumable compact FORMATION confluence audit. No stored per-minute derivatives."""
import argparse, json, shutil, fcntl, os
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_confluence_v16 as core
from engine.live.data import quant_features_orderflow_v151 as integrity
from engine.live.data import quant_features_orderflow_v14 as of
from engine.live.data import quant_features_volume_v13 as vol
from engine.live.data.quant_features_orderflow_audit_v14 import archive_snapshot, atomic_json, safe_write
from engine.live.data.quant_features_geometry_audit_v12 import parent,read_event,sha
from engine.live.data.quant_features_geometry_v12 import enrich,PROFILES,evaluate,stats
from engine.live.data.quant_features_orderflow_v15 import align
from engine.live.data.quant_features_footprint_v13 import dayms,daystr,DAY
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import aggregate

PROFILES_ALL=('ALL',*PROFILES)
COHORTS=['cohort_'+x for x in PROFILES_ALL]
OUTCOMES=('GOOD_LOW_ADVERSE','NO_FOLLOWTHROUGH','ADVERSE','MIXED')

def classify_rows(e,h,lo,hi,unit='atr',good=1.,safe=.5,weak=.5,bad=1.):
    """Outcomes are valid only with completed original POST in same period.
    All source metrics from frozen events; ATR MAE is positive magnitude."""
    suffix=f'_atr_{h}' if unit=='atr' else f'_{h}'
    eligible=e.close_ms.gt(lo)&e.close_ms.le(hi)&e.entry_ms.ge(e.close_ms)&(e.entry_ms+h*60000<=hi)
    eligible &= np.isfinite(e[[f'{k}_{h}' for k in ('mfe','mae','return')]].to_numpy(float)).all(axis=1)
    v=core.outcome(e['mfe'+suffix],e['mae'+suffix],e['return'+suffix],good,safe,weak,bad)
    return pd.Series(np.where(eligible,v,'CENSORED'),index=e.index)

def matrix(e,s,run,start,end):
    rows=[]
    for (tf,side),g0 in e.groupby(['tf','direction'],sort=True):
        for profile in PROFILES_ALL:
            g=g0[g0['cohort_'+profile].eq(True)]
            if g.empty:continue
            for h in s['horizons']:
                for split,l,r in [('dev',s['calibration_end_ms'],s['development_end_ms']),('check',s['development_end_ms'],s['end_ms'])]:
                    lo=max(l,start);hi=min(r,end)
                    if lo>=hi:continue
                    a=g[g.close_ms.gt(lo)&g.close_ms.le(hi)].copy()
                    if a.empty:continue
                    a['outcome']=classify_rows(a,h,lo,hi);valid=a.outcome.ne('CENSORED')
                    def add(pattern,bucket,sub,known_good_rate,known_outcomes=None):
                        ev=sub[sub.outcome.ne('CENSORED')];n=len(ev);rate=float(ev.outcome.eq('GOOD_LOW_ADVERSE').mean()) if n else np.nan
                        row=dict(run=run,tf=int(tf),direction=side,profile=profile,horizon_min=int(h),split=split,pattern=pattern,bucket=bucket,**stats(sub,ev,h))
                        row.update({k.lower():int(ev.outcome.eq(k).sum()) for k in OUTCOMES})
                        row.update(good_rate_pct=100*rate,known_good_baseline_pct=100*known_good_rate,good_lift_pp=100*(rate-known_good_rate),sample_ok=bool(n>=50 and ev.symbol.nunique()>=10))
                        for outcome in OUTCOMES:
                            total=int(known_outcomes.eq(outcome).sum()) if known_outcomes is not None else 0
                            row['prevalence_'+outcome.lower()+'_pct']=100*int(ev.outcome.eq(outcome).sum())/total if total else np.nan
                        rows.append(row)
                    base=float(a.loc[valid,'outcome'].eq('GOOD_LOW_ADVERSE').mean()) if valid.any() else np.nan
                    add('BASELINE','ALL',a,base)
                    for p in core.PATTERNS:
                        known=a[p].isin([0.,1.]);ref=a[known&valid];rate=float(ref.outcome.eq('GOOD_LOW_ADVERSE').mean()) if len(ref) else np.nan
                        for bucket,mask in [('YES',a[p].eq(1)),('NO',a[p].eq(0)),('UNKNOWN',~known)]:
                            if mask.any():add(p,bucket,a[mask],rate if bucket!='UNKNOWN' else np.nan,ref.outcome if bucket!='UNKNOWN' else None)
    return pd.DataFrame(rows)

def run_audit(runs,root,volume,out,start_day,end_day,symbols=None,plan_only=False,allow_partial=False,reserve_gib=5.5):
    parents=[parent(p) for p in runs];root=Path(root).resolve();volroot=Path(volume).resolve();out=Path(out).resolve();base=parents[0][1];dataset=Path(base['dataset']).resolve();ds=json.loads((dataset/'plan.json').read_text());start=dayms(start_day);end=dayms(end_day)+DAY
    if not 0<end-start<=60*DAY or reserve_gib<5 or start<ds['origin_ms'] or end>ds['end_ms']:raise ValueError('Invalid dates/reserve (minimum 5 GiB)')
    if len({r.name for r,_,_ in parents})!=len(parents):raise ValueError('Duplicate parent names')
    vm=json.loads((volroot/'summary.json').read_text());vh=sha(volroot/'summary.json')
    if vm['version']!=vol.VERSION or vm['phase']!='COMPLETE' or (volroot/'RUNNING').exists():raise ValueError('Incomplete volume parent')
    for r,s,h in parents:
        if Path(s['dataset']).resolve()!=dataset or s['dataset_sha256']!=base['dataset_sha256'] or any(s['source_hashes'][k]!=base['source_hashes'].get(k) for k in s['symbols']):raise ValueError('Dataset mismatch')
        if not any(x['name']==r.name and x['summary_sha256']==h for x in vm['parents']):raise ValueError('Volume parent mismatch')
    for p in [dataset,root,volroot,*[r for r,_,_ in parents]]:
        if p==out or p in out.parents or out in p.parents:raise ValueError('Output overlaps source')
    syms=sorted(set(base['symbols'] if symbols is None else symbols));tfs=sorted({int(tf) for _,s,_ in parents for tf in s['tfs']});days=[daystr(d) for d in range(start,end,DAY)]
    if not syms or any(not set(syms)<=set(s['symbols']) for _,s,_ in parents):raise ValueError('Unknown symbols')
    code_dir=Path(__file__).parent;modules=['quant_features_confluence_v16.py','quant_features_confluence_audit_v16.py','quant_features_orderflow_v151.py','quant_features_orderflow_v15.py','quant_features_orderflow_v14.py','quant_features_orderflow_audit_v14.py','quant_features_geometry_v12.py','quant_features_geometry_audit_v12.py','quant_features_volume_v13.py','quant_features_footprint_v13.py','rsi_pump_divergence_v2.py','rsi_market_history_v351.py','rsi_market_core.py']
    static=dict(version=core.VERSION,parents=[dict(name=r.name,path=str(r),summary_sha256=h) for r,s,h in parents],dataset=str(dataset),dataset_sha256=base['dataset_sha256'],root=str(root),volume=str(volroot),volume_summary_sha256=vh,symbols=syms,tfs=tfs,start=start_day,end=end_day,start_ms=start,end_ms=end,allow_partial=allow_partial,reserve_gib=reserve_gib,scales=list(core.SCALES),patterns=list(core.PATTERNS),cohorts=list(PROFILES_ALL),label='ATR: GOOD MFE>=1 MAE<=.5 return>0; ADVERSE MAE>=1 return<=0; NO_FOLLOWTHROUGH MFE<.5; else MIXED',code_hashes={k:sha(code_dir/k) for k in modules})
    if (out/'plan.json').exists():
        plan=json.loads((out/'plan.json').read_text())
        if any(plan.get(k)!=v for k,v in static.items()):raise ValueError('Frozen plan differs; new output required')
    else:plan=dict(static,archives=archive_snapshot(root,syms,days))
    missing=[(s,d) for s,aa in plan['archives'].items() for d,h in aa.items() if h is None]
    print('UQ_V16_PLAN',json.dumps(dict(symbols=len(syms),tfs=tfs,planned=len(syms)*len(days),missing=len(missing),missing_symbols=sorted({s for s,d in missing}),start=start_day,end=end_day,reserve_gib=reserve_gib,allow_partial=allow_partial,output=str(out)),ensure_ascii=False),flush=True)
    if plan_only:return plan
    if missing and not allow_partial:raise ValueError('Missing archives; explicitly --allow-partial for known missing coverage')
    reserve=int(reserve_gib*1024**3);out.mkdir(parents=True,exist_ok=True)
    with (out/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (out/'plan.json').exists() and json.loads((out/'plan.json').read_text())!=plan:raise ValueError('Concurrent plan change')
        if not (out/'plan.json').exists():atomic_json(out/'plan.json',plan)
        ph=sha(out/'plan.json')
        if (out/'summary.json').exists() and not (out/'RUNNING').exists():
            m=json.loads((out/'summary.json').read_text())
            if m['plan_sha256']!=ph or any(sha(out/k)!=v for k,v in m['file_hashes'].items()):raise ValueError('Completed run corrupt')
            print('UQ_V16_ALREADY_COMPLETE');return m
        (out/'RUNNING').touch();hashes={};coverage=[]
        for k,symbol in enumerate(syms,1):
            ck=out/'checkpoints'/(symbol+'.json');files=[out/'cases'/r.name/(symbol+'.csv.gz') for r,_,_ in parents]
            if ck.exists():
                c=json.loads(ck.read_text())
                if c['plan_sha256']!=ph or set(c['hashes'])!={str(p.relative_to(out)) for p in files} or any(sha(out/p)!=h for p,h in c['hashes'].items()):raise ValueError('Corrupt checkpoint '+symbol)
                resumed=True
            else:
                if shutil.disk_usage(out).free<reserve+128*1024**2:raise RuntimeError('PAUSED_LOW_DISK before symbol '+symbol)
                grid,meta=load_symbol(dataset,ds,symbol)
                if meta['sha256']!=base['source_hashes'][symbol]:raise ValueError('Source hash mismatch')
                strict,direct,diag,quality=integrity.reconstruct_compare(grid,ds['origin_ms'],tfs,root,symbol,plan['archives'][symbol],start,end)
                ctx={}
                for tf in tfs:
                    b,t=aggregate(grid,ds['origin_ms'],tf);m=(t>start)&(t<=end);ctx[tf]=core.structure_context(b[m],t[m],align(t[m],direct[tf],tf))
                cov=[]
                for (r,s,_),p in zip(parents,files):
                    raw=read_event(r,s,symbol)
                    if raw.empty:
                        for col in ['pair_id','h2_ms','anchor_ms','entry_ms',*[v[0] for v in PROFILES.values()],*[f'{k}{a}_{hh}' for hh in s['horizons'] for k in ('mfe','mae','return') for a in ('','_atr')]]:
                            if col not in raw:raw[col]=pd.Series(dtype='object' if col=='pair_id' else float)
                    e=core.cohort_flags(enrich(raw));e=e[e.close_ms.gt(start)&e.close_ms.le(end)].copy();rel=f'features/{r.name}/{symbol}.csv.gz';vp=volroot/rel
                    if sha(vp)!=vm['file_hashes'][rel]:raise ValueError('Volume feature hash mismatch '+str(vp))
                    vf=pd.read_csv(vp)
                    if len(e):e=vol.join_features(e,vf)
                    else:
                        for col in [vol.STATUS,*vol.FIELDS]:e[col]=pd.Series(dtype=float)
                    attrs=[]
                    for row in e.to_dict('records'):
                        attrs.append(core.pair_features(ctx[int(row['tf'])],row,direct[int(row['tf'])]))
                    f=pd.concat([e.reset_index(drop=True),pd.DataFrame(attrs,index=range(len(e)))],axis=1)
                    if f.empty:
                        for col in (*of.FIELDS,of.STATUS,*core.PATTERNS):
                            if col not in f:f[col]=pd.Series(dtype=float)
                    # compact catalog; retain all anchors, original POST, V13 anatomy and V16 features
                    safe_write(p,lambda tmp:f.to_csv(tmp,index=False,compression='gzip'),reserve)
                    for tf in s['tfs']:
                        z=f[f.tf.eq(tf)];cov.append(dict(run=r.name,symbol=symbol,tf=int(tf),formations=len(z),cohort_all=int(z.cohort_ALL.sum()),flow_ok=int(z[of.STATUS].eq('OK').sum()),bars=len(direct[tf]),direct_valid=int(direct[tf].valid.sum()),strict_valid=int(strict[tf].valid.sum()),recovered=int((direct[tf].valid&~strict[tf].valid).sum()),missing_days=sum(h is None for h in plan['archives'][symbol].values())))
                c=dict(plan_sha256=ph,hashes={str(p.relative_to(out)):sha(p) for p in files},coverage=cov);ck.parent.mkdir(parents=True,exist_ok=True);atomic_json(ck,c);resumed=False
            coverage.extend(c['coverage']);hashes.update(c['hashes']);print(f'UQ_V16 {k}/{len(syms)} {symbol} resumed={resumed}',flush=True)
        # Parent hashes rechecked before finalization. Matrix reads only needed columns.
        if sha(volroot/'summary.json')!=vh:raise ValueError('Volume parent changed')
        matrices=[]
        for r,s,h in parents:
            if sha(r/'summary.json')!=h:raise ValueError('Event parent changed')
            needed=['symbol','tf','direction','close_ms','entry_ms',*COHORTS,*core.PATTERNS,*[f'{k}{a}_{hh}' for hh in s['horizons'] for k in ('mfe','mae','return') for a in ('','_atr')]]
            parts=[]
            for symbol in syms:
                p=out/'cases'/r.name/(symbol+'.csv.gz');f=pd.read_csv(p,usecols=needed)
                if len(f):parts.append(f)
            if parts:matrices.append(matrix(pd.concat(parts,ignore_index=True),s,r.name,start,end))
            print('UQ_V16_MATRIX',r.name,flush=True)
        mat=pd.concat(matrices,ignore_index=True) if matrices else pd.DataFrame(columns=['run','tf','direction','profile','horizon_min','split','pattern','bucket'])
        for name,f in [('coverage.csv',pd.DataFrame(coverage)),('confluence_matrix.csv',mat)]:
            safe_write(out/name,lambda p:f.to_csv(p,index=False),reserve);hashes[name]=sha(out/name)
        m=dict(**static,phase='COMPLETE',plan_sha256=ph,file_hashes=hashes,formations=sum(x['formations'] for x in coverage),flow_ok=sum(x['flow_ok'] for x in coverage),matrix_rows=len(mat),missing_archives=len(missing));atomic_json(out/'summary.json',m);(out/'RUNNING').unlink();print('UQ_V16_COMPLETE',json.dumps({k:m[k] for k in ['formations','flow_ok','matrix_rows','missing_archives']}),flush=True);return m

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',nargs='+',required=True);p.add_argument('--volume-run',required=True);p.add_argument('--footprint-root',required=True);p.add_argument('--output',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--symbols',nargs='+');p.add_argument('--plan',action='store_true');p.add_argument('--allow-partial',action='store_true');p.add_argument('--reserve-gib',type=float,default=5.5);a=p.parse_args();run_audit(a.run,a.footprint_root,a.volume_run,a.output,a.start,a.end,a.symbols,a.plan,a.allow_partial,a.reserve_gib)
if __name__=='__main__':main()

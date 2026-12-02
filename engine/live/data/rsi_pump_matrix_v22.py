"""Offline PRE-only profile matrix over V2 signals and stored POST excursions.
No order execution, no Redis, no modifications to previous runs.
"""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_audit_v2 import VERSION,MODE,TRADE_STAGES
from engine.live.data.rsi_pump_divergence_v2 import HORIZONS,HIGHER_HORIZONS,STEP

SIGNAL_COLUMNS=['event_id','symbol','tf','stage','close_ms','h1_ms','pump_pct','h1_rsi','delta_rsi','extension_pct','gap_bars','pullback_pct','relative_quote_volume','confluence_1m_5min']
POST_COLUMNS=['event_id','delay_bars','horizon_min','entry_open_ms','status','mfe_pct','mae_pct','return_pct']
DEFAULT_HORIZONS=(5,15,30,60,240,480,1440)

def profiles(pumps=(2,5,10,15,20),rsis=(85,90,95),deltas=(3,5,10),heights=(.1,.5,1),gaps=((2,20),(3,15)),pullbacks=(0,),volumes=(0,),confluence=(False,)):
    for p,r,d,h,g,b,v,c in itertools.product(pumps,rsis,deltas,heights,gaps,pullbacks,volumes,confluence):
        if not (p>=0 and 0<=r<=100 and d>=0 and h>=0 and 2<=g[0]<=g[1]<=20 and b>=0 and v>=0):raise ValueError('Invalid profile')
        yield dict(pump_min=p,rsi_min=r,delta_min=d,height_min=h,gap_min=g[0],gap_max=g[1],pullback_min=b,volume_min=v,confluence_1m=bool(c))

def read_inputs(paths,horizons,delay):
    summaries=[];signals=[];outcomes=[];seen=set();fingerprint=None
    for path in map(Path,paths):
        s=json.loads((path/'summary.json').read_text(encoding='utf-8'))
        if s['version']!=VERSION or s['mode']!=MODE:raise ValueError(f'Incompatible run {path}')
        direction=s.get('direction','SHORT')
        if direction not in ('SHORT','LONG'):raise ValueError('Invalid direction')
        key=(direction,s['dataset_sha256'],s['start_ms'],s['end_ms'],s['rules'],sorted(s['symbols']))
        if fingerprint is None:fingerprint=key
        if key!=fingerprint:raise ValueError('Runs must have identical dataset, symbols, interval and rules')
        if seen.intersection(s['tfs']):raise ValueError('Overlapping timeframes; use disjoint runs')
        seen.update(s['tfs']);summaries.append(s)
        if not s['event_count']:
            if s['outcome_count']:raise ValueError('Empty events with outcomes')
            continue
        e=pd.read_csv(path/'signals.csv',usecols=SIGNAL_COLUMNS)
        if len(e)!=s['event_count'] or e.event_id.duplicated().any() or not set(e.tf)<=set(s['tfs']):raise ValueError('Invalid event count/identity')
        e=e[e.stage.isin(TRADE_STAGES)].copy()
        if not (e.close_ms.gt(s['start_ms'])&e.close_ms.le(s['end_ms'])&e.h1_ms.lt(e.close_ms)).all():raise ValueError('Invalid timestamps')
        if direction=="LONG":e["h1_rsi"]=100-e["h1_rsi"]
        signals.append(e)
        if not s['outcome_count']:
            if len(e):raise ValueError('Missing outcomes')
            continue
        n=0;parts=[]
        for chunk in pd.read_csv(path/'excursions.csv',usecols=lambda x:x in POST_COLUMNS,chunksize=150_000):
            n+=len(chunk)
            sub=chunk[(chunk.delay_bars==delay)&chunk.horizon_min.isin(horizons)]
            if len(sub):parts.append(sub)
        if n!=s['outcome_count']:raise ValueError('Invalid outcome count')
        if parts:
            o=pd.concat(parts,ignore_index=True)
            if o.duplicated(['event_id','horizon_min']).any() or not set(o.event_id)<=set(e.event_id):raise ValueError('Invalid outcome identity')
            outcomes.append(o)
        for tf,part in e.groupby('tf'):
            supported=set(HORIZONS+(HIGHER_HORIZONS if tf>15 else ()))&set(horizons)
            for h in supported:
                if not parts or len(o[(o.horizon_min==h)&o.event_id.isin(part.event_id)])!=len(part):raise ValueError(f'Missing outcomes TF={tf}, horizon={h}')
    if not summaries:raise ValueError('No runs')
    ev=pd.concat(signals,ignore_index=True) if signals else pd.DataFrame(columns=SIGNAL_COLUMNS)
    post=pd.concat(outcomes,ignore_index=True) if outcomes else pd.DataFrame(columns=POST_COLUMNS)
    if ev.event_id.duplicated().any() or post.duplicated(['event_id','horizon_min']).any():raise ValueError('Duplicate identities')
    return summaries,ev,post

def profile_mask(e,p):
    keep=(e.pump_pct>=p['pump_min'])&(e.h1_rsi>=p['rsi_min'])&(e.delta_rsi>=p['delta_min'])&(e.extension_pct>=p['height_min'])&(e.gap_bars>=p['gap_min'])&(e.gap_bars<=p['gap_max'])
    if p['pullback_min']>0:keep &= e.pullback_pct>=p['pullback_min']
    if p['volume_min']>0:keep &= e.relative_quote_volume>=p['volume_min']
    if p['confluence_1m']:keep &= e.confluence_1m_5min.astype(str).str.lower().eq('true') & (e.tf>1)
    return keep.to_numpy(dtype=bool)

def metrics(e,idx,valid,arrays,target,adverse):
    chosen=idx[valid[idx]];n=len(chosen)
    result=dict(selected=len(idx),evaluable=n,censored=len(idx)-n,symbols=int(e.symbol.iloc[chosen].nunique()),days=int((e.close_ms.iloc[chosen]//86400000).nunique()))
    for key in ('mfe_med','mfe_p75','mae_med','return_mean','return_med','hit_target_pct','adverse_hit_pct','hit_target_mae_le_pct'):
        result[key]=None
    if n:
        m,a,r=(x[chosen] for x in arrays)
        result.update(mfe_med=float(np.median(m)),mfe_p75=float(np.quantile(m,.75)),mae_med=float(np.median(a)),return_mean=float(r.mean()),return_med=float(np.median(r)),hit_target_pct=float(100*(m>=target).mean()),adverse_hit_pct=float(100*(a>=adverse).mean()),hit_target_mae_le_pct=float(100*((m>=target)&(a<=adverse)).mean()))
    return result

def build_matrix(ev,post,start,end,profile_list,horizons=DEFAULT_HORIZONS,delay=1,target=.5,adverse=.5,min_dev=50,min_check=20):
    if end<=start or not 0<target or not 0<adverse or delay not in (0,1) or min_dev<1 or min_check<1:raise ValueError('Invalid matrix options')
    split=start+((end-start)*2//3//STEP)*STEP;rows=[]
    for (tf,stage),raw in ev.groupby(['tf','stage'],sort=True):
        e=raw.sort_values(['close_ms','symbol','event_id']).reset_index(drop=True)
        # Select the first eligible event per physical H1, per profile and stage,
        # BEFORE checking POST availability. Later outcome cannot determine selection.
        anchors=pd.factorize(pd.MultiIndex.from_frame(e[['symbol','h1_ms']]))[0]
        times=e.close_ms.to_numpy(dtype=np.int64)
        pre=[]
        for p in profile_list:
            if p['confluence_1m'] and tf==1:continue
            hits=np.flatnonzero(profile_mask(e,p))
            if not len(hits):continue
            _,first=np.unique(anchors[hits],return_index=True)
            idx=hits[np.sort(first)]
            pre.append((p,len(hits),idx,idx[times[idx]<=split],idx[times[idx]>split]))
        for h in horizons:
            if h not in HORIZONS+(HIGHER_HORIZONS if tf>15 else ()):continue
            q=post[(post.horizon_min==h)&(post.delay_bars==delay)&post.event_id.isin(e.event_id)].set_index('event_id').reindex(e.event_id)
            if q.status.isna().any():raise ValueError('Missing outcome for supported horizon')
            if not q.status.isin(['OK','CENSORED']).all():raise ValueError('Unknown outcome status')
            entry=q.entry_open_ms.to_numpy(dtype=np.int64)
            if not np.array_equal(entry,times+delay*STEP):raise ValueError('Entry timestamp mismatch')
            arrays=tuple(q[k].to_numpy(dtype=float) if k in q else np.full(len(e),np.nan) for k in ('mfe_pct','mae_pct','return_pct'))
            valid=q.status.eq('OK').to_numpy()
            if np.any(valid&(~np.isfinite(np.vstack(arrays)).all(axis=0)|(arrays[0]<0)|(arrays[1]<0)|(entry+h*STEP>end))):raise ValueError('Invalid excursion data')
            dev_valid=valid&(entry+h*STEP<=split)
            for p,nraw,idx,didx,cidx in pre:
                row=dict(tf=int(tf),stage=stage,delay_bars=delay,horizon_min=h,**p,raw_signals=nraw,unique_h1=len(idx))
                for prefix,sub,mask in (('all',idx,valid),('dev',didx,dev_valid),('check',cidx,valid)):
                    row.update({prefix+'_'+k:v for k,v in metrics(e,sub,mask,arrays,target,adverse).items()})
                row['reference_p01']=bool(tf==3 and stage=='CONFIRM_1' and p==dict(pump_min=5,rsi_min=85,delta_min=5,height_min=.1,gap_min=2,gap_max=20,pullback_min=0,volume_min=0,confluence_1m=False))
                row['sample_ok']=row['dev_evaluable']>=min_dev and row['check_evaluable']>=min_check
                # Selection/rank eligibility uses discovery only; check is a diagnostic, not selection evidence.
                row['dev_rank_eligible']=row['dev_evaluable']>=min_dev
                rows.append(row)
        print(f'MATRIX TF={tf} stage={stage} profiles_with_signals={len(pre)} rows={len(rows)}',flush=True)
    return pd.DataFrame(rows)

def file_sha(path):
    with Path(path).open('rb') as f:
        h=hashlib.sha256()
        for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
    return h.hexdigest()

def run(paths,output,profile_list,horizons=DEFAULT_HORIZONS,delay=1,target=.5,adverse=.5,min_dev=50,min_check=20):
    paths=list(map(Path,paths));output=Path(output)
    if output.exists():raise FileExistsError(output)
    horizons=tuple(sorted(set(horizons)))
    if not horizons or not set(horizons)<=set(HORIZONS+HIGHER_HORIZONS):raise ValueError('Invalid horizons')
    profile_list=list(profile_list)
    if not profile_list or len(profile_list)>10000:raise ValueError('Invalid profile count (max 10000)')
    if delay not in (0,1):raise ValueError('Invalid delay')
    s,e,p=read_inputs(paths,horizons,delay);start,end=s[0]['start_ms'],s[0]['end_ms']
    f=build_matrix(e,p,start,end,profile_list,horizons,delay,target,adverse,min_dev,min_check)
    direction=s[0].get("direction","SHORT")
    if direction=="LONG" and len(f):
        f["direction"]="LONG";f["rsi_max"]=100-f["rsi_min"]
    output.mkdir(parents=True,exist_ok=False)
    if len(f):
        f=f.sort_values(['tf','stage','horizon_min','dev_rank_eligible','dev_mfe_med'],ascending=[True,True,True,False,False]);
        top=f[f.dev_rank_eligible].groupby(['tf','stage','horizon_min'],sort=False).head(10)
    else:top=f
    f.to_csv(output/'matrix.csv',index=False);top.to_csv(output/'top_mfe.csv',index=False)
    if len(f):
        for filename,col in [('top_balanced.csv','dev_hit_target_mae_le_pct'),('top_target.csv','dev_hit_target_pct'),('top_return.csv','dev_return_mean')]:
            f[f.dev_rank_eligible].sort_values([col,'dev_evaluable'],ascending=False).groupby(['tf','stage','horizon_min'],sort=False).head(10).to_csv(output/filename,index=False)
    if len(f):f[f.reference_p01].to_csv(output/'reference_p01.csv',index=False)
    manifest=dict(version='PUMP_MATRIX_V22',mode='EXPLORATORY_NO_FILLS',runs=[dict(name=x.name,summary_sha256=file_sha(x/'summary.json'),signals_sha256=file_sha(x/'signals.csv'),excursions_sha256=file_sha(x/'excursions.csv')) for x in paths],dataset_sha256=s[0]['dataset_sha256'],tfs=sorted({tf for x in s for tf in x['tfs']}),start_ms=start,end_ms=end,split_ms=start+((end-start)*2//3//STEP)*STEP,delay_bars=delay,horizons=list(horizons),target_pct=target,adverse_pct=adverse,min_dev=min_dev,min_check=min_check,profiles=len(profile_list),matrix_rows=len(f),rank='development median MFE descending; check not independent',dedup='first eligible stage per symbol/tf/H1 within profile; before outcomes')
    if direction=='LONG':manifest.update(direction='LONG',rsi_semantics='rsi_min is mirrored 100-RSI; use rsi_max for actual L1 maximum')
    (output/'summary.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8');print(json.dumps(manifest,indent=2));return manifest

def main():
    p=argparse.ArgumentParser();p.add_argument('--runs',nargs='+',required=True);p.add_argument('--output',required=True);p.add_argument('--horizons',nargs='+',type=int,default=list(DEFAULT_HORIZONS));p.add_argument('--delay',type=int,choices=[0,1],default=1);p.add_argument('--target',type=float,default=.5);p.add_argument('--adverse',type=float,default=.5);p.add_argument('--min-dev',type=int,default=50);p.add_argument('--min-check',type=int,default=20);p.add_argument('--pumps',nargs='+',type=float,default=[2,5,10,15,20]);p.add_argument('--rsis',nargs='+',type=float,default=[85,90,95]);p.add_argument('--deltas',nargs='+',type=float,default=[3,5,10]);p.add_argument('--heights',nargs='+',type=float,default=[.1,.5,1]);p.add_argument('--gaps',nargs='+',default=['2:20','3:15']);p.add_argument('--pullbacks',nargs='+',type=float,default=[0]);p.add_argument('--volumes',nargs='+',type=float,default=[0]);p.add_argument('--with-confluence',action='store_true');a=p.parse_args();gaps=[tuple(map(int,x.split(':'))) for x in a.gaps];run(a.runs,a.output,profiles(a.pumps,a.rsis,a.deltas,a.heights,gaps,a.pullbacks,a.volumes,(False,True) if a.with_confluence else (False,)),a.horizons,a.delay,a.target,a.adverse,a.min_dev,a.min_check)
if __name__=='__main__':main()

"""Incremental LUX holdout from 2026-12-12 UTC. Independent offline research.
Uses frozen V2/V3/V31/V32/V333/V34B functions, no engine/UI changes.
Run from repository root. --stage screen then --stage execute.
Only the additional closed 30m candles and missing selected 1m paths are downloaded.
"""
import argparse, hashlib, json, time
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v34b as vb

STEP=1800000
MIN=60000
START=int(pd.Timestamp('2026-12-01T00:00:00Z').value//1000000)
NEW=int(pd.Timestamp('2026-12-12T00:00:00Z').value//1000000)
MONTH='dec_fresh'
VERSION='UQ_LUX_DEC_FRESH_HOLDOUT_V1'
FLAGS=['selected_'+r for r in vb.ADV]
FEATURES=['event_id','symbol','signal_ms','asof_ms','focus_first_seen_ms',
          'focus_last_seen_ms','volume_ratio','signal_return_pct',
          'focus_age_hours','range_6h_pct','atr_ratio_6h','volume_ratio_pre_6h',
          'behavior','base_hours_3pct','range_ratio_2h']

def require(ok,msg):
    if not ok: raise ValueError(msg)

def readj(p): return json.loads(Path(p).read_text())
def sha(p): return v32.hashfile(p)
def savej(p,x): v32.write_json(p,x)
def dfread(p):return pd.read_csv(p,float_precision='round_trip')
def get_checked(p,key,digest):
    f=p/key; require(sha(f)==digest,'Hash mismatch '+str(f));return dfread(f)
def savecsv(p,d):
    tmp=p.with_name(p.name+'.tmp')
    d.to_csv(tmp,index=False,compression='gzip' if p.name.endswith('.gz') else None)
    tmp.replace(p)
def utc(ms):return pd.Timestamp(ms,unit='ms',tz='UTC').isoformat()
def clock(cutoff):
    now=int(time.time()*1000)//STEP*STEP
    if cutoff=='now':return now
    t=pd.Timestamp(cutoff)
    require(t.tz is not None,'Cutoff must contain timezone (Z/UTC)')
    x=int(t.value//1000000)
    require(x%STEP==0 and x<=now,'Cutoff must be a closed 30m boundary, not future')
    return x

def select_rules(e,ctx):
    eligible=e[~e.symbol.isin(v32.PILOT)]
    qs={r:v31.select(x,120) for r,x in v33.cohorts(eligible).items()}
    b=qs['NEW_B'].merge(ctx.rename(columns={k:k+'_prev' for k in ctx if k!='close_ms'}).rename(columns={'close_ms':'asof_ms'}),on='asof_ms',how='left',validate='many_to_one',indicator=True)
    require(b['_merge'].eq('both').all(),'Missing PRE context')
    b=b.drop(columns='_merge')
    for r,c in zip(vb.ADV[3:],(b.breadth_up_6h_pct_prev.ge(50),np.isfinite(b.range_ratio_2h)&b.range_ratio_2h.le(1),b.base_hours_3pct.isin([3,4,6]),np.isfinite(b.signal_return_pct)&b.signal_return_pct.le(3))):
        qs[r]=b[c].copy()
    require(set(qs)==set(vb.RULES),'Rule mismatch')
    return qs

def selected_abc(e,qs):
    ids=set().union(*(set(qs[r].event_id) for r in vb.ADV[:3]))
    q=e[e.event_id.isin(ids)].copy()
    for r in vb.ADV:q['selected_'+r]=q.event_id.isin(qs[r].event_id)
    return q

def verify_prefix(e,original,oldabc,qs):
    # Verify all original signals and rule-critical PRE features before continuing.
    old=e[e.signal_ms.lt(NEW)][FEATURES].sort_values('event_id').reset_index(drop=True)
    exp=original[FEATURES].sort_values('event_id').reset_index(drop=True)
    pd.testing.assert_frame_equal(old,exp,check_dtype=False,check_exact=False,rtol=1e-9,atol=1e-9)
    replay=selected_abc(e[e.signal_ms.lt(NEW)],qs)[['event_id']+FLAGS].sort_values('event_id').reset_index(drop=True)
    prior=oldabc[oldabc.month.eq('dec')][['event_id']+FLAGS].sort_values('event_id').reset_index(drop=True)
    pd.testing.assert_frame_equal(replay,prior,check_dtype=False)

def screen_stats(qs,o,cut):
    rows=[]
    for r,q in qs.items():
        q=q[q.signal_ms.ge(NEW)]
        for h in v32.v3.HORIZONS:
            w=o[o.event_id.isin(q.event_id)&o.horizon_min.eq(h)]
            require(len(w)==len(q) and not w.event_id.duplicated().any(),'POST count mismatch')
            z=w[w.status.eq('OK')]
            require(set(z.event_id)==set(q[q.signal_ms+h*MIN<=cut].event_id),'Unexpected maturity or coverage')
            rows.append(dict(rule=r,horizon_min=h,selected=len(q),evaluable=len(z),pending=len(q)-len(z),
                             mean_pct=z.net_pct.mean(),median_pct=z.net_pct.median(),positive_pct=100*z.net_pct.gt(0).mean() if len(z) else np.nan))
    return pd.DataFrame(rows)

def screen(parent,oldroot,out,plan):
    mark=out/'screen_summary.json'
    if mark.exists():
        m=readj(mark); require(m['phase']=='COMPLETE' and m['plan']==plan,'Screen checkpoint mismatch')
        for n,d in m['hashes'].items():require(sha(out/n)==d,'Screen file modified '+n)
        print('SCREEN ALREADY COMPLETE',m['new_activations'],flush=True);return m
    pm,original=v33.parent(parent)
    require(len(pm['symbols'])==290 and len(original)==50049 and not any(pm[k] for k in ('errors','coverage_excluded','endpoint_excluded')),'Unexpected December parent; no partial universe')
    require((pm['plan']['start_ms'],pm['plan']['end_ms'])==(START,NEW),'Unexpected parent dates')
    require(set(pm['symbols'])==set(pm['plan']['symbols']),'Universe mismatch')
    oldm,oldabc,_,_,_=vb.load(oldroot)
    require(oldm['events']==887 and int(oldabc.month.eq('dec').sum())==98,'Unexpected V34B parent')
    cut=plan['cutoff_ms'];barroot=out/'bars30';barroot.mkdir(exist_ok=True)
    shards=out/'replay_shards';shards.mkdir(exist_ok=True)
    ee=[];oo=[];ctxmeta={'symbols':pm['symbols'],'hashes':{}}
    lo=START-int(pm['plan']['warmup_days'])*v32.DAY
    old_hi=NEW+2*v32.DAY
    for s in sorted(pm['symbols']):
        name=s+'_bars.csv.gz'; bp=barroot/name; dr=shards/s; dr.mkdir(exist_ok=True); done=dr/'done.json'
        if done.exists():
            d=readj(done)
            require(d['plan']==plan and sha(bp)==d['bars_sha256'],'Replay checkpoint differs '+s)
            for n,h in d['hashes'].items():require(sha(dr/n)==h,'Shard mismatch '+s)
            if d['events']:
                ee.append(dfread(dr/'events.csv.gz'));oo.append(dfread(dr/'outcomes.csv.gz'))
            ctxmeta['hashes'][name]=d['bars_sha256'];continue
        base=v32.v1.validate(get_checked(parent,name,pm['hashes'][name]))
        require(v32.coverage(base,lo,old_hi)['full'],'Missing old 30m coverage '+s)
        cache=dr/'extension.csv.gz'; cm=dr/'extension.json'
        if cut>old_hi:
            if cm.exists(): ext=v32.v1.validate(get_checked(dr,cache.name,readj(cm)['sha256']))
            else:
                ext=v32.load_bars(s,old_hi,cut)
                require(v32.coverage(ext,old_hi,cut)['full'],'Missing new 30m coverage '+s)
                savecsv(cache,ext);savej(cm,{'sha256':sha(cache)})
            require(v32.coverage(ext,old_hi,cut)['full'],'Invalid extension checkpoint '+s)
            base=pd.concat([base,ext],ignore_index=True)
        base=v32.v1.validate(base[base.close_ms.le(cut)])
        require(v32.coverage(base,lo,cut)['full'],'Combined coverage invalid '+s)
        savecsv(bp,base)
        # V32 replay end is exclusive. Include the last CLOSED bar as a signal;
        # V3 marks its unavailable outcome CENSORED. No future bars read.
        e,_,o=v32.replay(s,base,START,cut+STEP)
        hs={}
        if len(e):
            for n,d in [('events.csv.gz',e),('outcomes.csv.gz',o)]:
                savecsv(dr/n,d);hs[n]=sha(dr/n)
            # Read checkpoints with identical precision on fresh and resumed runs.
            ee.append(dfread(dr/'events.csv.gz'));oo.append(dfread(dr/'outcomes.csv.gz'))
        savej(done,dict(plan=plan,bars_sha256=sha(bp),events=len(e),hashes=hs))
        ctxmeta['hashes'][name]=sha(bp)
        print('HOLDOUT 30M',s,len(base),'new',int(e.signal_ms.ge(NEW).sum()) if len(e) else 0,flush=True)
    e=pd.concat(ee,ignore_index=True);o=pd.concat(oo,ignore_index=True)
    require(e.event_id.is_unique and e.signal_ms.le(cut).all(),'Signal identity/cutoff violation')
    ctx=v33.context(barroot,ctxmeta)
    qs=select_rules(e,ctx)
    verify_prefix(e,original,oldabc,qs)
    fresh=e[e.signal_ms.ge(NEW)].copy()
    q=selected_abc(fresh,qs).assign(month=MONTH,sample='DEC_FRESH')
    o=o[o.event_id.isin(fresh.event_id)].copy()
    files={'events_new.csv.gz':fresh,'abc_new.csv.gz':q,'outcomes_new.csv.gz':o,'screen_16_rules.csv':screen_stats(qs,o,cut)}
    for n,d in files.items():savecsv(out/n,d)
    m=dict(version=VERSION,phase='COMPLETE',plan=plan,new_activations=len(fresh),abc_events=len(q),old_prefix_activations=50049,old_abc_verified=98,bar_hashes=ctxmeta['hashes'],hashes={n:sha(out/n) for n in files})
    savej(mark,m)
    print('HOLDOUT SCREEN COMPLETE',len(fresh),'ABC',len(q),'cutoff',utc(cut),flush=True)
    return m

def intervals(ts):
    ans=[]
    for lo,hi in sorted(ts):
        if ans and lo<=ans[-1][1]:ans[-1][1]=max(ans[-1][1],hi)
        else:ans.append([lo,hi])
    return ans

def missing_gaps(wanted,have):
    x=pd.Index(wanted).difference(pd.Index(have)).sort_values().to_numpy(dtype=np.int64)
    if not len(x):return []
    return [(int(r[0]-MIN),int(r[-1])) for r in np.split(x,np.where(np.diff(x)!=MIN)[0]+1)]

def join_minutes(frags):
    if not frags:return pd.DataFrame(columns=v32.v1.COLS)
    z=pd.concat(frags,ignore_index=True)[v32.v1.COLS]
    duplicate=z[z.close_ms.duplicated(keep=False)]
    require(not duplicate.drop_duplicates().close_ms.duplicated().any(),'Conflicting cached minute rows')
    return v33.validate_minute(z.drop_duplicates('close_ms'))

def mature(q,cut,h):return q[q.signal_ms+h*MIN<=cut].copy()
def collect_minutes(q,oldmins,out,m):
    cut=m['plan']['cutoff_ms'];barroot=out/'bars30'
    folder=out/'minute_shards';folder.mkdir(exist_ok=True)
    rows=[];audit=[];inv=[]
    past=oldmins[oldmins.close_ms.gt(NEW)&oldmins.close_ms.le(cut)]
    for s,g in q.groupby('symbol',sort=True):
        windows=[(int(t),min(int(t)+240*MIN,cut)) for t in g.signal_ms if t+STEP<=cut]
        if not windows:continue
        w=intervals(windows);wanted=np.concatenate([np.arange(a+MIN,b+MIN,MIN,dtype=np.int64) for a,b in w])
        old=past[past.symbol.eq(s)&past.close_ms.isin(wanted)]
        fr=[old[v32.v1.COLS]] if len(old) else []
        cached=join_minutes(fr);missing=missing_gaps(wanted,cached.close_ms)
        for lo,hi in missing:
            p=folder/f'{s}_{lo}_{hi}.csv.gz';mark=p.with_suffix('.json')
            if mark.exists():b=v33.validate_minute(get_checked(folder,p.name,readj(mark)['sha256']))
            else:
                b=v33.download_minute(s,lo,hi)
                require(np.array_equal(b.close_ms,np.arange(lo+MIN,hi+MIN,MIN)),'Incomplete 1m fetch '+s)
                savecsv(p,b);savej(mark,{'sha256':sha(p)})
            require(np.array_equal(b.close_ms,np.arange(lo+MIN,hi+MIN,MIN)),'Minute checkpoint gap '+s)
            fr.append(b)
        b=join_minutes(fr)
        require(np.array_equal(b.close_ms,wanted),'Merged coverage mismatch '+s)
        ref=v32.v1.validate(get_checked(barroot,s+'_bars.csv.gz',m['bar_hashes'][s+'_bars.csv.gz']))
        for x in g.itertuples(index=False):
            lo=int(x.signal_ms);hi=min(lo+240*MIN,cut)
            if hi-lo<STEP:continue
            z=b[b.close_ms.gt(lo)&b.close_ms.le(hi)]
            rr=ref[ref.close_ms.gt(lo)&ref.close_ms.le(hi)]
            full,rec=v33.audit_minute_shard(z,rr,lo,hi)
            ok=full and rec['groups']==(hi-lo)//STEP and rec['blocking_mismatch']==0 and rec['missing_groups']==0
            audit.append(dict(event_id=x.event_id,symbol=s,available_minutes=(hi-lo)//MIN,validated=bool(ok),reconciliation=rec))
            require(ok,'Blocking 1m audit: '+x.event_id+' '+str(rec))
            rows.append(z.assign(event_id=x.event_id,symbol=s,month=MONTH))
        inv.append(dict(symbol=s,events=len(g),minutes_required=len(wanted),reused_from_old=len(cached),missing_before_checkpoints=len(wanted)-len(cached)))
        print('HOLDOUT 1M',s,len(wanted),'reused',len(cached),flush=True)
    b=pd.concat(rows,ignore_index=True) if rows else pd.DataFrame(columns=v32.v1.COLS+['event_id','symbol','month'])
    return b,audit,pd.DataFrame(inv,columns=['symbol','events','minutes_required','reused_from_old','missing_before_checkpoints'])

def report(q,b,oldabc,oldb,cut,configs,group):
    rows=[];ledgers=[];trades=[];omits=[]
    for label,(rule,h,tp,sl,slots,lev) in configs.items():
        allnew=q[q['selected_'+rule]]
        eligible=mature(allnew,cut,h)
        t=vb.trades(eligible,b,h,tp,sl)
        # Extend exact old historical selection, retaining open positions and cash
        # at the boundary. With immature new signals excluded, this is as of the
        # maturity cutoff per horizon, not a live mark-to-market account.
        prev=vb.trades(oldabc[oldabc['selected_'+rule]],oldb,h,tp,sl)
        for stress in (False,True):
            cost='stress' if stress else 'base'
            for scope,tt in [('NEW_ONLY',t),('CONTINUOUS',pd.concat([prev,t],ignore_index=True))]:
                meta=dict(group=group,config=label,rule=rule,horizon_min=h,tp_pct=tp,sl_pct=sl,slots=slots,leverage=lev,cost=cost,scope=scope,new_signals=len(allnew),new_mature=len(eligible),pending=len(allnew)-len(eligible))
                if tt.empty:
                    rows.append(dict(meta,status='NO_MATURE_SIGNALS',executed=0,omitted=0,
                                     new_executed=0,new_omitted=0,new_pnl=0.,end_equity=1000.,
                                     return_pct=0.,book_drawdown_pct=0.,win_pct=np.nan,profit_factor=np.nan))
                    continue
                try:
                    r,taken,omitted,ledger=vb.simulate(tt,slots,lev,1000.,stress,True)
                except ValueError as ex:
                    rows.append(dict(meta,status='BLOCKED_MODEL',error=str(ex),return_pct=np.nan));continue
                new_ids=set(eligible.event_id)
                nx=taken[taken.event_id.isin(new_ids)] if len(taken) else taken
                no=omitted[omitted.event_id.isin(new_ids)] if len(omitted) else omitted
                rows.append(dict(meta,status='OK',new_executed=len(nx),new_omitted=len(no),
                                 new_pnl=float(nx.pnl.sum()) if len(nx) else 0.,
                                 **{k:v for k,v in r.items() if k!='slots'}))
                for dst,part in ((trades,taken),(omits,omitted),(ledgers,ledger)):
                    if len(part):dst.append(part.assign(config=label,group=group,cost=cost,scope=scope))
    return pd.DataFrame(rows),trades,omits,ledgers

def execute(out,m,oldroot):
    final=out/'execution_summary.json'
    if final.exists():
        x=readj(final);require(x['plan']==m['plan'],'Execution checkpoint differs')
        for n,h in x['hashes'].items():require(sha(out/n)==h,'Execution output modified '+n)
        print('EXECUTION ALREADY COMPLETE',out,flush=True);return
    q=get_checked(out,'abc_new.csv.gz',m['hashes']['abc_new.csv.gz'])
    # Preserve boolean flags even when the new event set is empty.
    for f in FLAGS:q[f]=q[f].astype(bool)
    _,oldabc,oldb,_,_=vb.load(oldroot)
    b,audit,inv=collect_minutes(q,oldb,out,m)
    require(all(x['validated'] for x in audit),'Partial 1m audit')
    cut=m['plan']['cutoff_ms']
    # All seven families at the fixed Compression30 config for a like-for-like
    # comparison (not seven separately optimized strategies).
    common={r:(r,30,5.,4.25,2,5) for r in vb.ADV}
    results=[];trades=[];omits=[];ledgers=[]
    for group,cfg in [('COMMON_7',common),('FROZEN_8',vb.CANDIDATES)]:
        a,t,o,l=report(q,b,oldabc,oldb,cut,cfg,group)
        results.append(a);trades.extend(t);omits.extend(o);ledgers.extend(l)
    def combine(x):return pd.concat(x,ignore_index=True) if x else pd.DataFrame()
    files={'minutes_new.csv.gz':b,'minute_inventory.csv':inv,'candidate_results.csv':pd.concat(results,ignore_index=True),'executed.csv.gz':combine(trades),'omitted.csv.gz':combine(omits),'ledger.csv.gz':combine(ledgers)}
    for n,d in files.items():savecsv(out/n,d)
    savej(out/'minute_audit.json',dict(phase='COMPLETE',blocked=0,events=audit))
    hashes={n:sha(out/n) for n in [*files,'minute_audit.json']}
    savej(final,dict(version=VERSION,phase='COMPLETE',plan=m['plan'],events_with_1m=len(audit),minute_rows=len(b),hashes=hashes))
    print('HOLDOUT EXECUTION COMPLETE',out/'candidate_results.csv',flush=True)
    print(files['candidate_results.csv'][['group','config','scope','cost','new_signals','new_mature','pending','status','return_pct']].to_string(index=False),flush=True)

def self_test():
    assert intervals([(0,2*MIN),(MIN,3*MIN),(4*MIN,5*MIN)])==[[0,3*MIN],[4*MIN,5*MIN]]
    assert missing_gaps([MIN,2*MIN,3*MIN],[MIN])==[(MIN,3*MIN)]
    q=pd.DataFrame({'signal_ms':[NEW,NEW+STEP,NEW+2*STEP]})
    assert len(mature(q,NEW+2*STEP,30))==2 and len(mature(q,NEW+2*STEP,120))==0
    # Prior B consumes cooldown across the date boundary.
    e=pd.DataFrame({'event_id':['old','new1','new2'],'symbol':['BTCUSDT']*3,'signal_ms':[NEW-STEP,NEW,NEW+3*STEP]})
    assert set(v31.select(e,120).event_id)=={'old','new2'}
    print('SELF TEST OK: gap merging, candle maturity and cross-boundary cooldown')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage',choices=['screen','execute'],default='screen')
    p.add_argument('--cutoff',default='now',help='now or explicit closed UTC 30m timestamp')
    p.add_argument('--root',default='reports/quant_features_v1')
    p.add_argument('--out',default='reports/quant_features_v1/lux_dec12_17_holdout')
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if a.self_test:return self_test()
    root=Path(a.root);parent=root/'lux_v32_dec_11d';oldroot=root/'lux_v34b_102d'
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True);pp=out/'plan.json'
    saved=readj(pp) if pp.exists() else None
    cut=saved['cutoff_ms'] if saved and a.cutoff=='now' else clock(a.cutoff)
    require(NEW<cut<=int(time.time()*1000)//STEP*STEP,'Invalid closed cutoff')
    plan=dict(version=VERSION,start_ms=NEW,cutoff_ms=cut,parent_sha256=sha(parent/'summary.json'),v34b_sha256=sha(oldroot/'summary.json'),source_sha256=sha(__file__),engines={x.__name__:sha(x.__file__) for x in (v32.v1,v32.v2,v32.v3,v31,v32,v33,vb,vb.v)})
    if saved:require(saved==plan,'Different plan; use a new --out')
    else:savej(pp,plan)
    print('FIXED CUTOFF',utc(cut),'start',utc(NEW),'stage',a.stage,flush=True)
    if a.stage=='screen':screen(parent,oldroot,out,plan)
    else:
        require((out/'screen_summary.json').exists(),'Run screen first')
        m=screen(parent,oldroot,out,plan)
        execute(out,m,oldroot)

if __name__=='__main__':main()

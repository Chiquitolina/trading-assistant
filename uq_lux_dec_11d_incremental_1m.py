"""December 1–11, 2026: read-only historical inputs, confirmed ABC 1m execution windows.
Default: dry-run inventory. --download: fill only absent minutes, checkpoint per
symbol/month, reconcile each event with immutable December 30m parent.
Run from crypto-botardo root. No production changes. UTC throughout.
"""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import pandas as pd
import numpy as np

MIN = 60000
MONTHS = ('dec',)
CACHE_MONTHS = ('sep', 'oct', 'nov')
EXPECTED = dict(dec=98)
START, END = 1796083200000, 1797033600000
RULES = ('NEW_A','NEW_B','NEW_C','B_BREADTH_PRE50','B_RANGE_RATIO_2H_LE1','B_BASE_3_4_6','B_SIGNAL_LE3')

def need(ok, message):
    if not ok: raise ValueError(message)

def sha(p):
    with open(p,'rb') as f:
        h=hashlib.sha256()
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
        return h.hexdigest()

def readj(p): return json.loads(p.read_text())

def writej(p,obj):
    t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(obj,indent=2,allow_nan=False));t.replace(p)

def merge_intervals(intervals):
    result=[]
    for lo,hi in sorted(intervals):
        need(lo<hi and lo%MIN==hi%MIN==0,'Invalid interval')
        if result and lo<=result[-1][1]:result[-1][1]=max(hi,result[-1][1])
        else:result.append([lo,hi])
    return result

def wanted_times(intervals):
    return pd.Index(np.concatenate([np.arange(lo+MIN,hi+MIN,MIN,dtype=np.int64) for lo,hi in intervals]),name='close_ms')

def gaps(wanted, present):
    missing=wanted.difference(pd.Index(present)).sort_values().to_numpy(dtype=np.int64)
    if not len(missing):return []
    runs=np.split(missing,np.where(np.diff(missing)!=MIN)[0]+1)
    return [(int(r[0]-MIN),int(r[-1])) for r in runs]

def join_rows(frames,cols):
    if not frames:return pd.DataFrame(columns=cols)
    b=pd.concat(frames,ignore_index=True)[cols]
    dup=b[b.close_ms.duplicated(keep=False)]
    if len(dup):
        need(not dup.drop_duplicates().close_ms.duplicated().any(),'Conflicting cached minute observations; audit required')
    return b.drop_duplicates('close_ms').sort_values('close_ms').reset_index(drop=True)

def self_test():
    assert merge_intervals([(0,3*MIN),(2*MIN,4*MIN),(6*MIN,7*MIN)])==[[0,4*MIN],[6*MIN,7*MIN]]
    w=wanted_times([[0,4*MIN],[6*MIN,7*MIN]])
    assert list(w)==[MIN,2*MIN,3*MIN,4*MIN,7*MIN]
    assert gaps(w,[MIN,3*MIN])==[(MIN,2*MIN),(3*MIN,4*MIN),(6*MIN,7*MIN)]
    assert not gaps(w,w)
    a=pd.DataFrame({'close_ms':[MIN],'open':[1.]})
    assert len(join_rows([a,a],list(a)))==1
    try:join_rows([a,a.assign(open=2.)],list(a))
    except ValueError:pass
    else:raise AssertionError('Conflict must block')
    print('SELF TEST OK: merging, boundaries, gaps, duplicates, conflicting cache')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',default='/tmp/UQ_LUX_DEC_11D_16_RULES_DETAIL.zip')
    p.add_argument('--root',default='reports/quant_features_v1')
    p.add_argument('--horizon',type=int,default=240,choices=[240])
    p.add_argument('--download',action='store_true')
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if a.self_test:return self_test()
    from engine.live.data import quant_features_lux_horizontal_v33 as v
    root=Path(a.root); source=Path(a.input)
    out=root/f'lux_dec_11d_abc_incremental_1m_{a.horizon}m'
    source_hash=sha(source); frames={}; parents={}; old={}
    with ZipFile(source) as z:
        need(z.testzip() is None,'Input ZIP CRC failure')
        audit=json.loads(z.read('audit.json'))
        need(audit['population']=='UNSEEN_SYMBOLS' and audit['cooldown_min']==120 and audit['variants_filter_after_B_cooldown'],'Unexpected source policy')
        amap={r['month']:r for r in audit['months']}
        for month in MONTHS:
            parent=root/'lux_v32_dec_11d'; screen=root/'lux_v33_dec_11d_screen'
            ar=amap[month]
            need((ar['start_ms'],ar['end_ms'])==(START,END) and ar['abc_unique']==98 and ar['events']==50049,'Unexpected December source period/count')
            need(sha(parent/'summary.json')==ar['parent_sha256'] and sha(screen/'summary.json')==ar['screen_sha256'],'Full-month manifest mismatch '+month)
            pm,e=v.parent(parent); parents[month]=(parent,pm)
            q=pd.read_csv(z.open(f'{month}/abc_events.csv'),float_precision='round_trip')
            need(len(q)==EXPECTED[month] and q.event_id.is_unique,'ABC count/identity mismatch '+month)
            need(q.event_id.eq(q.symbol+':'+q.signal_ms.astype(str)).all() and (q.signal_ms-q.asof_ms).eq(30*MIN).all(),'Invalid event identity or PRE cutoff')
            need(q.signal_ms.ge(START).all() and q.signal_ms.lt(END).all(),'Signal outside December window')
            need(len(e)==pm['events']==50049 and len(pm['symbols'])==290,'Parent count mismatch')
            ids=set(q.event_id); need(ids<=set(e.event_id),'Event absent from parent')
            need(q[['selected_NEW_A','selected_NEW_B','selected_NEW_C']].any(axis=1).all(),'Event outside ABC union')
            for rule in RULES:
                need(int(q['selected_'+rule].sum())==ar['rules'][rule]['full'],'Rule count mismatch '+rule)
            frames[month]=q
    # Legacy 15-day caches end before December. Check actual declared boundaries
    # rather than re-reading millions of irrelevant rows. Optional caches only.
    for month in CACHE_MONTHS:
            prep=root/f'lux_v33_{month}_minutes_abc'
            if not (prep/'plan.json').exists():continue
            plan=readj(prep/'plan.json')
            if plan['hi_ms']<=START or plan['lo_ms']>=END+a.horizon*MIN:continue
            cov=readj(prep/'coverage.json')
            need(plan['parent_sha256']==sha(root/f'lux_v32_{month}_15d'/'summary.json'),'Old cache parent mismatch')
            need(not cov['pending'],'Old cache not fully processed')
            recs={}
            for r in cov['records']+cov['quarantined']:
                s=r['symbol']; name=s+'_1m.csv.gz'
                need(s not in recs,'Duplicate cache symbol')
                if r.get('status')=='QUARANTINED': recs[s]=(prep/'quarantine'/name,r['sha256'])
                else:recs[s]=(prep/'minutes'/name,r['hashes'][name])
            old[month]=recs
    # The completed 91-day incremental export is optional; reuse only actual
    # matching symbol/timestamps, after verifying its exact previously audited ZIP hash.
    previous=Path('/tmp/UQ_LUX_91D_ABC_EXECUTION_1M_240M.zip')
    previous_rows={}
    previous_hash=None
    if previous.exists():
        previous_hash=sha(previous)
        need(previous_hash=='56bde86169585772f72b21add8a32aa0416d724539e5c81680f829b04303cb3b','Previous 91d ZIP differs from audited copy; move it aside or verify before reuse')
        with ZipFile(previous) as z:
            pa=json.loads(z.read('audit.json'))
            need(pa['phase']=='COMPLETE' and pa['blocked']==0,'Prior execution export not complete')
            pb=pd.read_csv(z.open('minutes.csv'),float_precision='round_trip')
            pb=pb[pb.close_ms.gt(START)&pb.close_ms.le(END+a.horizon*MIN)]
            previous_rows={s:g for s,g in pb.groupby('symbol')}
    plan_id=dict(version='ABC_INCREMENTAL_DEC_11D_V1',input_sha256=source_hash,horizon_min=a.horizon,months=amap)
    if a.download:
        out.mkdir(parents=True,exist_ok=True)
        pp=out/'plan.json'
        if pp.exists():need(readj(pp)==plan_id,'Existing checkpoint plan differs')
        else:writej(pp,plan_id)
        (out/'shards').mkdir(exist_ok=True)
    stats=[]; audit_rows=[]; events_out=[]; bars_out=[]; minutes_out=[]
    for month in MONTHS:
        q=frames[month]; parent,pm=parents[month]
        for symbol,g in q.groupby('symbol',sort=True):
            intervals=merge_intervals([(int(t),int(t)+a.horizon*MIN) for t in g.signal_ms])
            wanted=wanted_times(intervals); cols=v.v1.COLS; fragments=[]; provenance=[]
            for cache_month in old:
                item=old[cache_month].get(symbol)
                if item is None:continue
                f,digest=item
                need(sha(f)==digest,'Old cache hash mismatch '+str(f))
                b=v.validate_minute(pd.read_csv(f,float_precision='round_trip'))
                frag=b[b.close_ms.isin(wanted)]
                if len(frag):
                    fragments.append(frag);provenance.append(dict(month=cache_month,sha256=digest,rows=len(frag)))
            if symbol in previous_rows:
                frag=previous_rows[symbol]
                frag=frag[frag.close_ms.isin(wanted)][cols]
                if len(frag):
                    fragments.append(frag);provenance.append(dict(month='91d_export',sha256=previous_hash,rows=len(frag)))
            cached=join_rows(fragments,cols); missing=gaps(wanted,cached.close_ms)
            stats.append(dict(month=month,symbol=symbol,events=len(g),required=len(wanted),reused=len(cached),missing=len(wanted)-len(cached),requests_min=sum((hi-lo+1000*MIN-1)//(1000*MIN) for lo,hi in missing)))
            if not a.download:continue
            shard=out/'shards'/f'{month}_{symbol}.csv.gz'; marker=shard.with_suffix('.json')
            if marker.exists():
                saved=readj(marker);need(saved['sha256']==sha(shard),'Checkpoint hash mismatch')
                b=v.validate_minute(pd.read_csv(shard,float_precision='round_trip'))
            else:
                for lo,hi in missing:
                    # Independently persisted intervals survive interruption mid-symbol.
                    gap=out/'shards'/f'{month}_{symbol}_{lo}_{hi}.csv.gz'; gm=gap.with_suffix('.json')
                    if gm.exists():
                        need(readj(gm)['sha256']==sha(gap),'Gap checkpoint hash mismatch')
                        x=v.validate_minute(pd.read_csv(gap,float_precision='round_trip'))
                    else:
                        x=v.download_minute(symbol,lo,hi)
                        need(x.close_ms.tolist()==list(range(lo+MIN,hi+MIN,MIN)),'Incomplete downloaded interval')
                        temp=gap.with_suffix('.tmp.gz');x.to_csv(temp,index=False,compression='gzip');temp.replace(gap)
                        writej(gm,dict(sha256=sha(gap)))
                    need(x.close_ms.tolist()==list(range(lo+MIN,hi+MIN,MIN)),'Gap checkpoint coverage mismatch')
                    fragments.append(x)
                b=v.validate_minute(join_rows(fragments,cols))
                need(b.close_ms.tolist()==wanted.tolist(),'Incomplete merged minute coverage')
                temp=shard.with_suffix('.tmp.gz');b.to_csv(temp,index=False,compression='gzip');temp.replace(shard)
                writej(marker,dict(sha256=sha(shard)))
            need(b.close_ms.tolist()==wanted.tolist(),'Checkpoint coverage mismatch')
            ref=v.v1.validate(v.checked(parent,pm,symbol+'_bars.csv.gz'))
            blocked=0
            for row in g.itertuples(index=False):
                lo=int(row.signal_ms); hi=lo+a.horizon*MIN
                w=b[b.close_ms.gt(lo)&b.close_ms.le(hi)].copy()
                r=ref[ref.close_ms.gt(lo)&ref.close_ms.le(hi)].copy()
                full,rec=v.audit_minute_shard(w,r,lo,hi)
                ok=bool(full and len(r)==a.horizon//30 and rec['groups']==a.horizon//30 and not rec['blocking_mismatch'] and not rec['missing_groups'])
                blocked+=not ok
                audit_rows.append(dict(month=month,event_id=row.event_id,symbol=symbol,validated=ok,cache_sources=provenance,shard_sha256=sha(shard),reconciliation=rec))
                minutes_out.append(w.assign(month=month,event_id=row.event_id,symbol=symbol))
                bars_out.append(r.assign(month=month,event_id=row.event_id,symbol=symbol))
            events_out.append(g.assign(month=month))
            print('ABC1M',month,symbol,'events',len(g),'reused',len(cached),'missing',len(wanted)-len(cached),'blocked',blocked,flush=True)
    inventory=pd.DataFrame(stats)
    print(inventory.groupby('month')[['events','required','reused','missing','requests_min']].sum().to_string(),flush=True)
    print('TOTAL',inventory[['events','required','reused','missing','requests_min']].sum().to_dict(),flush=True)
    if not a.download:
        print('DRY RUN: no downloads and no files changed');return
    need(len(audit_rows)==sum(EXPECTED.values()),'Incomplete event export')
    blocked=sum(not r['validated'] for r in audit_rows)
    dest=Path(f'/tmp/UQ_LUX_DEC_11D_ABC_EXECUTION_1M_{a.horizon}M.zip')
    tmp=dest.with_suffix('.partial.zip')
    with ZipFile(tmp,'w',ZIP_DEFLATED,compresslevel=5) as z:
        z.writestr('events.csv',pd.concat(events_out,ignore_index=True).to_csv(index=False))
        z.writestr('minutes.csv',pd.concat(minutes_out,ignore_index=True).to_csv(index=False))
        z.writestr('bars30.csv',pd.concat(bars_out,ignore_index=True).to_csv(index=False))
        z.writestr('inventory.csv',inventory.to_csv(index=False))
        z.writestr('audit.json',json.dumps(dict(plan=plan_id,phase='BLOCKED' if blocked else 'COMPLETE',blocked=blocked,events=audit_rows),indent=2,allow_nan=False))
    with ZipFile(tmp) as z:need(z.testzip() is None,'Output CRC failure')
    tmp.replace(dest)
    print('EXPORT',dest,'BLOCKED EVENTS',blocked,'NO PORTFOLIO' if blocked else 'ALL EVENT WINDOWS VALIDATED',flush=True)

if __name__=='__main__':main()

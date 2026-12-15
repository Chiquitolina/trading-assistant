
"""Read-only export for UQ LUX 91d. Uses existing V33 rule selection, no network.
Run from repository root: PYTHONPATH=. python /tmp/uq_lux_91d_signal_audit.py
"""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from engine.live.data import quant_features_lux_horizontal_v31 as v31

MONTHS = ('sep', 'oct', 'nov')
RULES_NEW = ('B_BREADTH_PRE50', 'B_RANGE_RATIO_2H_LE1', 'B_BASE_3_4_6', 'B_SIGNAL_LE3')
EXPECTED = {'sep': (166898, 87), 'oct': (149508, 63), 'nov': (133865, 72)}
HORIZONS = (30, 60, 120, 240, 480, 720, 1440, 2880)

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def add_variants(b, ctx):
    # Frozen study: filter AFTER original B cooldown; discarded B still consumes cooldown.
    require(ctx.close_ms.is_unique, 'Duplicate context time')
    require(b.event_id.is_unique, 'Duplicate B events')
    require((b.signal_ms-b.asof_ms).eq(1800000).all(), 'PRE cutoff mismatch')
    c = ctx.rename(columns={k:k+'_prev' for k in ctx if k!='close_ms'}).rename(columns={'close_ms':'asof_ms'})
    b = b.merge(c, on='asof_ms', how='left', validate='many_to_one', indicator=True)
    require(b['_merge'].eq('both').all(), 'Missing PRE context timestamp')
    b = b.drop(columns='_merge')
    flags = {
        'B_BREADTH_PRE50': np.isfinite(b.breadth_up_6h_pct_prev) & b.breadth_up_6h_pct_prev.ge(50),
        'B_RANGE_RATIO_2H_LE1': np.isfinite(b.range_ratio_2h) & b.range_ratio_2h.le(1),
        'B_BASE_3_4_6': b.base_hours_3pct.isin([3,4,6]),
        'B_SIGNAL_LE3': np.isfinite(b.signal_return_pct) & b.signal_return_pct.le(3),
    }
    for r, f in flags.items():
        b[r] = f
    return b

def statistics(o, q, rule, month, sample, cutoff):
    rows=[]
    y=o[o.event_id.isin(q.event_id)].copy()
    for h in HORIZONS:
        z=y[y.horizon_min.eq(h) & y.status.eq('OK')]
        require(len(z)==len(q), f'Incomplete POST {month} {rule} {sample} {h}')
        if sample=='OLD_PURGED':
            z=z[z.exit_ms.le(cutoff)]
        r=z.net_pct
        rows.append(dict(month=month,rule=rule,sample=sample,horizon_min=h,
            selected=len(q),evaluable=len(z),excluded_post_overlap=len(q)-len(z),
            distinct_instants=z.signal_ms.nunique(),
            days=pd.to_datetime(z.signal_ms,unit='ms',utc=True).dt.floor('D').nunique(),
            mean_pct=r.mean(),median_pct=r.median(),positive_pct=100*r.gt(0).mean() if len(r) else np.nan,
            equal_time_mean_pct=z.groupby('signal_ms').net_pct.mean().mean(),
            mean_without_best_pct=(r.sum()-r.max())/(len(r)-1) if len(r)>1 else np.nan))
    return rows

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--root',default='reports/quant_features_v1')
    a.add_argument('--out',default='/tmp/UQ_LUX_91D_16_RULES_DETAIL.zip')
    args=a.parse_args(); root=Path(args.root); dest=Path(args.out)
    require(not dest.exists(), 'Output exists; choose --out with a new name')
    tmp=dest.with_suffix('.partial.zip'); require(not tmp.exists(),'Partial output exists; use new --out')
    audit=[]; rows=[]
    with ZipFile(tmp,'w',ZIP_DEFLATED,compresslevel=5) as z:
        for month in MONTHS:
            p=root/f'lux_v32_{month}_full'; s=root/f'lux_v33_{month}_full_screen'
            m,e=v33.parent(p); sm=json.loads((s/'summary.json').read_text())
            require(sm.get('phase')=='COMPLETE' and sm['parent_sha256']==v32.hashfile(p/'summary.json'), 'Screen parent mismatch')
            require(len(e)==m['events']==sm['events']==EXPECTED[month][0], 'Unexpected event count')
            require(len(m['symbols'])==290 and not m['errors'] and not m['coverage_excluded'] and not m['endpoint_excluded'], 'Incomplete universe')
            start,end=int(m['plan']['start_ms']),int(m['plan']['end_ms']); cutoff=start+15*86400000
            require(start<cutoff<end,'Bad sample boundary')
            require(e.signal_ms.ge(start).all() and e.signal_ms.lt(end).all(),'Signal outside declared interval')
            o=v33.checked(p,m,'outcomes.csv.gz')
            require(not o.duplicated(['event_id','horizon_min']).any() and set(o.event_id)==set(e.event_id) and len(o)==len(e)*len(HORIZONS),'POST identity mismatch')
            ctx=v33.checked(s,sm,'context.csv.gz'); screen=v33.checked(s,sm,'screen.csv')
            eligible=e[~e.symbol.isin(v32.PILOT)]
            qs={r:v31.select(q,120) for r,q in v33.cohorts(eligible).items()}
            b=add_variants(qs['NEW_B'],ctx)
            require(len(b)==EXPECTED[month][1], 'B count mismatch')
            qs.update({r:b[b[r]].copy() for r in RULES_NEW})
            require(len(qs)==16,'Rule count mismatch')
            for r,q in qs.items():
                old=q[q.signal_ms.lt(cutoff)]; new=q[q.signal_ms.ge(cutoff)]
                full=statistics(o,q,r,month,'FULL',cutoff)
                if r in v33.RULES:
                    expected=screen[(screen.population=='UNSEEN_SYMBOLS') & (screen.cooldown_min==120) & (screen.rule==r)].sort_values('horizon_min')
                    require(len(expected)==8 and (expected.selected==len(q)).all(),'Screen count mismatch '+r)
                    require(np.allclose(expected.mean_pct,[x['mean_pct'] for x in full],rtol=1e-9,atol=1e-9,equal_nan=True),'Screen means mismatch '+r)
                rows.extend(full)
                for label,sample in [('OLD_1_15',old),('OLD_PURGED',old),('NEW_16_END',new)]:
                    rows.extend(statistics(o,sample,r,month,label,cutoff))
            # A/B/C union detail for next-stage incremental 1m plan; do not export ALL raw events.
            ids=set().union(*(set(qs[r].event_id) for r in ('NEW_A','NEW_B','NEW_C')))
            abc=e[e.event_id.isin(ids)].copy()
            for r in ('NEW_A','NEW_B','NEW_C')+RULES_NEW:
                abc['selected_'+r]=abc.event_id.isin(qs[r].event_id)
            abc['sample']=np.where(abc.signal_ms.lt(cutoff),'OLD_1_15','NEW_16_END')
            c=ctx.rename(columns={k:k+'_prev' for k in ctx if k!='close_ms'}).rename(columns={'close_ms':'asof_ms'})
            abc=abc.merge(c,on='asof_ms',how='left',validate='many_to_one')
            z.writestr(f'{month}/abc_events.csv',abc.to_csv(index=False))
            z.writestr(f'{month}/abc_outcomes.csv',o[o.event_id.isin(ids)].to_csv(index=False))
            z.writestr(f'{month}/b_events.csv',b.assign(sample=np.where(b.signal_ms.lt(cutoff),'OLD_1_15','NEW_16_END')).to_csv(index=False))
            audit.append(dict(month=month,start_ms=start,end_ms=end,cutoff_ms=cutoff,events=len(e),b=len(b),abc_unique=len(ids),parent_sha256=sm['parent_sha256'],screen_sha256=v32.hashfile(s/'summary.json'),rules={r:{'full':len(q),'old':int(q.signal_ms.lt(cutoff).sum()),'new':int(q.signal_ms.ge(cutoff).sum())} for r,q in qs.items()}))
            print(month.upper(),'OK',len(e),'B',len(b),'ABC unique',len(ids),flush=True)
            print({r:audit[-1]['rules'][r] for r in ('NEW_B',)+RULES_NEW},flush=True)
            del e,o,qs,b,abc,ctx,screen,eligible
        z.writestr('screen_16_rules.csv',pd.DataFrame(rows).to_csv(index=False))
        z.writestr('audit.json',json.dumps(dict(version='UQ_LUX_91D_SIGNAL_AUDIT_V1',population='UNSEEN_SYMBOLS',cooldown_min=120,variants_filter_after_B_cooldown=True,exit_model='Original 30m Time Exit only; no TP/SL or portfolio',B_SIGNAL_LE3='exploratory control, not frozen robust candidate',months=audit),indent=2))
    with ZipFile(tmp) as z:
        require(z.testzip() is None,'ZIP CRC failure')
    tmp.rename(dest)
    print('EXPORT COMPLETE',dest,flush=True)

if __name__=='__main__':
    main()

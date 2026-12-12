"""C.6.2.4: causal persistent zone registry, fixed seed geometry, common replay.
Source level expiry is retained in membership, but zone memory is an explicit new
hypothesis (no TTL within the observed dataset). No future-based ranking or merging.
"""
import hashlib
import numpy as np
import pandas as pd
from engine.live.data.quant_features_horizontal_v168c623 import (KEY, TF, STATE_COLUMNS, VISIT_COLUMNS, valid, pre_atr, replay_level, anchor_audit, visit_stats)

ZONE='PERSISTENT_ZONE'
MEMCOL=KEY+['zone_id','joined_ms','source_last_ms','origin','pivot1_ms','pivot2_ms','source_low','source_high','source_center','new_physical_pivots','union_width_pct']
ZCOL=KEY+['known_ms','last_ms','low','high','center','seed_method','seed_level_id','seed_width_pct','wide_seed']

def registry(levels,end,max_width_pct=.5):
    """Greedy deterministic birth order, fixed seed band, common intersection and
    bounded union of all historical member bands. Wide seeds preserved alone.
    No merging old IDs, no geometry changes, no ranking with future touch counts.
    """
    if not np.isfinite(max_width_pct) or max_width_pct<=0:raise ValueError('Invalid width cap')
    if levels.duplicated(KEY).any():raise ValueError('Duplicate source identities')
    zones=[];members=[];internal=[]
    for r in levels.sort_values(['known_ms','symbol','method','level_id'],kind='stable').to_dict('records'):
        if r['known_ms']>end:continue
        lo,hi,c=map(float,[r['low'],r['high'],r['center']]);t=int(r['known_ms'])
        if not np.isfinite([lo,hi,c]).all() or not 0<lo<=c<=hi or r['last_ms']<t:raise ValueError('Invalid source geometry/lifetime')
        width=100*(hi-lo)/c
        candidates=[]
        for j,z in enumerate(zones):
            if z['symbol']!=r['symbol'] or z['level_tf']!=r['level_tf'] or z['wide_seed']:continue
            u=internal[j];l=min(u['union_lo'],lo);h=max(u['union_hi'],hi)
            if max(u['core_lo'],lo)>min(u['core_hi'],hi) or 100*(h-l)/z['center']>max_width_pct+1e-10:continue
            candidates.append((abs(c-z['center'])/z['center'],z['known_ms'],z['level_id'],j))
        if candidates:j=min(candidates)[-1]
        else:
            token='|'.join(str(r[k]) for k in KEY);zid='Z'+hashlib.sha256(token.encode()).hexdigest()[:16]
            zones.append(dict(symbol=r['symbol'],method=ZONE,level_tf=r['level_tf'],level_id=zid,known_ms=t,last_ms=int(end),low=lo,high=hi,center=c,seed_method=r['method'],seed_level_id=r['level_id'],seed_width_pct=width,wide_seed=width>max_width_pct+1e-10))
            internal.append(dict(union_lo=lo,union_hi=hi,core_lo=lo,core_hi=hi,pivots=set()));j=len(zones)-1
        z=zones[j];u=internal[j];piv={(r['origin'],int(r[k])) for k in ('pivot1_ms','pivot2_ms')}
        new=len(piv-u['pivots']);u['pivots'].update(piv);u['union_lo']=min(u['union_lo'],lo);u['union_hi']=max(u['union_hi'],hi);u['core_lo']=max(u['core_lo'],lo);u['core_hi']=min(u['core_hi'],hi)
        members.append(dict(**{k:r[k] for k in KEY},zone_id=z['level_id'],joined_ms=t,source_last_ms=int(r['last_ms']),origin=r['origin'],pivot1_ms=int(r['pivot1_ms']),pivot2_ms=int(r['pivot2_ms']),source_low=lo,source_high=hi,source_center=c,new_physical_pivots=new,union_width_pct=100*(u['union_hi']-u['union_lo'])/z['center']))
    return pd.DataFrame(zones,columns=ZCOL),pd.DataFrame(members,columns=MEMCOL)

def replay(a,e,zones,near=2.,recent=48):
    if len(a)!=len(e) or (len(e)>1 and not np.all(np.diff(e)==TF)):raise ValueError('Expected contiguous 30m grid with explicit gaps')
    atr=pre_atr(a);rows=[];vis=[]
    for z in zones.to_dict('records'):
        r,v=replay_level(a,e,z,atr,near,recent);rows.extend(r);vis.extend(v)
    return pd.DataFrame(rows,columns=STATE_COLUMNS),pd.DataFrame(vis,columns=VISIT_COLUMNS)

def evidence(members,t):
    q=members[members.joined_ms.le(t)].copy();out=[]
    for zid,g in q.groupby('zone_id'):
        out.append(dict(level_id=zid,members=len(g),physical_pivots=int(g.new_physical_pivots.sum()),methods=g.method.nunique(),source_active=int(g.source_last_ms.gt(t).sum()),union_width_pct=g.union_width_pct.iloc[-1]))
    return pd.DataFrame(out,columns=['level_id','members','physical_pivots','methods','source_active','union_width_pct'])

def audit_registry(a,e,levels,end,cap=.5,near=2.,recent=48):
    anchors=pd.DataFrame([{**{k:r[k] for k in KEY},**anchor_audit(a,e,r)} for r in levels.to_dict('records')],columns=KEY+['anchor_status','anchor_gap_bars','anchor1_price','anchor2_price','anchor_gap_pct'])
    q=levels.merge(anchors,on=KEY,validate='one_to_one');z,m=registry(q[q.anchor_status.eq('VERIFIED')],end,cap);s,v=replay(a,e,z,near,recent)
    return z,m,s,v,anchors

def _probe(a,e,atr,j,lo,hi,side,bound):
    """Placebo known at close j; first eligible hit at j+1; same C623 barriers."""
    if j+1>=len(e) or e[j+1]>bound or not valid(a[j+1:j+2])[0]:return 'CENSORED',None
    o,h,l,c=a[j+1,:4];sc=atr[j+1]
    if not np.isfinite(sc) or sc<=0:return 'CENSORED',None
    if not(l<=hi and h>=lo and (o>=lo if side==1 else o<=hi)):return 'NO_TOUCH',int(e[j+1])
    prev=1 if c>hi else -1 if c<lo else 0
    for k in range(j+2,j+6):
        if k>=len(e) or e[k]>bound or not valid(a[k:k+1])[0]:return 'CENSORED',None
        c=a[k,3];rel=1 if c>hi else -1 if c<lo else 0
        if rel==-side and prev==-side:return 'BREAK_ACCEPTED',int(e[k])
        if (side==1 and c>=hi+.5*sc) or (side==-1 and c<=lo-.5*sc):return 'DEFENSE',int(e[k])
        prev=rel
    return 'TIMEOUT',int(e[j+5])

CONTROL_COL=['symbol','level_id','period','touch_ms','real_result','approach','distance_atr','width_atr','control_pre_ms','control_low','control_high','control_result','control_resolution_ms']

def controls(a,e,zones,visits,start,dev_end,end):
    """Descriptive matched placebo: earlier pre-close in same period, same side,
    same edge distance and width in PRE ATR. Match on past only, require same
    two-bar arming and exclude overlap with any zone known then. No reuse of
    pre-close per side. Real visits condition on touch; no-touch controls retained.
    Not a randomized test or independent sample.
    """
    atr=pre_atr(a);good=valid(a);used=set();rows=[];zz=zones.to_dict('records')
    _,v=visit_stats(visits,start,dev_end,end)
    for r in v.sort_values(['touch_ms','level_id']).itertuples():
        i=int(np.searchsorted(e,r.touch_ms))-1;side=1 if r.approach=='SUPPORT' else -1;lower=start if r.period=='DEV' else dev_end;bound=dev_end if r.period=='DEV' else end
        if i<1 or not np.isfinite(atr[i]) or atr[i]<=0 or not good[i]:continue
        dist=(a[i,3]-r.high if side==1 else r.low-a[i,3])/atr[i];width=(r.high-r.low)/atr[i]
        rec=dict(symbol=r.symbol,level_id=r.level_id,period=r.period,touch_ms=r.touch_ms,real_result=r.result,approach=r.approach,distance_atr=dist,width_atr=width,control_pre_ms=None,control_low=np.nan,control_high=np.nan,control_result='NO_MATCH',control_resolution_ms=None)
        # Strictly earlier time; outcome ends before real contact even at longest horizon.
        candidates=np.flatnonzero((e>lower)&(e<=r.touch_ms-6*TF)&np.isfinite(atr)&(atr>0)&good)
        # deterministic pseudo-random permutation; not chosen by future outcome
        seed=int(hashlib.sha256(f'{r.level_id}|{r.touch_ms}'.encode()).hexdigest()[:16],16)
        for j in np.random.default_rng(seed).permutation(candidates):
            if j<1 or (int(e[j]),side) in used or not good[j-1] or not np.isfinite(atr[j-1]) or atr[j-1]<=0 or dist<.5:continue
            c=a[j,3];edge=c-side*dist*atr[j];lo=edge-width*atr[j] if side==1 else edge;hi=edge if side==1 else edge+width*atr[j]
            if lo<=0:continue
            if side==1:armed=all(a[k,2]>hi and a[k,3]>=hi+.5*atr[k] for k in [j-1,j])
            else:armed=all(a[k,1]<lo and a[k,3]<=lo-.5*atr[k] for k in [j-1,j])
            if not armed or any(z['known_ms']<=e[j] and z['low']<=hi and z['high']>=lo for z in zz):continue
            used.add((int(e[j]),side));result,res=_probe(a,e,atr,j,lo,hi,side,bound);rec.update(control_pre_ms=int(e[j]),control_low=lo,control_high=hi,control_result=result,control_resolution_ms=res);break
        rows.append(rec)
    return pd.DataFrame(rows,columns=CONTROL_COL)

def control_stats(c):
    rows=[];ok=['DEFENSE','BREAK_ACCEPTED','TIMEOUT']
    for keys,g in c.groupby(['period','approach']):
        pair=g[g.real_result.isin(ok)&g.control_result.isin(ok)]
        rows.append(dict(period=keys[0],approach=keys[1],real_visits=len(g),matched=int(g.control_result.ne('NO_MATCH').sum()),no_touch=int(g.control_result.eq('NO_TOUCH').sum()),paired_evaluable=len(pair),real_defense_pct=100*pair.real_result.eq('DEFENSE').mean(),control_defense_pct=100*pair.control_result.eq('DEFENSE').mean()))
    return pd.DataFrame(rows)

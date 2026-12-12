"""Independent common 30m audit of frozen C.6.2 levels. No detection or trading.
States are available at the close; plotted forward from that close, never backwards.
A contact is armed by two fully separated candles, with a 0.5 PRE ATR departure.
Outcome is first later confirmed defense or 2 consecutive opposite closes, within
4 bars. Censor pending visits at gaps/end. All history is replayed before slicing.
"""
import numpy as np
import pandas as pd

M=60000
TF=30*M
KEY=['symbol','method','level_tf','level_id']
STATES=['ACTIVO','OBSERVACION','PERDIDO','DORMIDO','UNKNOWN']
STATE_COLUMNS=KEY+['close_ms','state','role','relation','distance_atr','atr_pre','age_hours','contacts_pre','defenses_pre','crosses_pre','flips_pre','last_touch_ms','last_defense_ms','lost','center','low','high']
VISIT_COLUMNS=KEY+['touch_ms','resolution_ms','approach','result','age_hours','atr_pre','center','low','high']


def valid(a):
    a=np.asarray(a);o,h,l,c=a[:,:4].T
    return np.isfinite(a[:,:4]).all(1)&(l>0)&(h>=np.maximum(o,c))&(l<=np.minimum(o,c))


def pre_atr(a):
    a=np.asarray(a,float);ok=valid(a);c=np.where(ok,a[:,3],np.nan);prev=np.r_[np.nan,c[:-1]]
    tr=np.maximum(a[:,1]-a[:,2],np.maximum(abs(a[:,1]-prev),abs(a[:,2]-prev)));tr[~ok]=np.nan
    return pd.Series(tr).rolling(14,min_periods=14).mean().shift(1).to_numpy()


def anchor_audit(a,e,lv):
    """Physical pivots from frozen anchors, not re-detection. UNKNOWN if unavailable."""
    r=2 if lv['method']=='HLL_NATIVE' else 3;col=1 if lv['origin']=='HIGH' else 2;sgn=1 if col==1 else -1
    ts=[int(lv[k])+TF for k in ('pivot1_ms','pivot2_ms')];known=int(lv['known_ms']);ix=np.searchsorted(e,ts)
    gap=(ts[1]-ts[0])/TF;minimum=5 if r==2 else 4;maximum=96 if r==2 else 80
    d=dict(anchor_status='UNKNOWN',anchor_gap_bars=gap,anchor1_price=np.nan,anchor2_price=np.nan,anchor_gap_pct=np.nan)
    if not minimum<=gap<=maximum or known<ts[1]+r*TF:
        d['anchor_status']='FAIL';return d
    if any(i>=len(e) or e[i]!=t or i-r<0 or i+r>=len(e) for i,t in zip(ix,ts)):return d
    if not valid(a[ix[0]-r:ix[1]+r+1]).all():return d
    if e[ix[1]+r]>known:return dict(d,anchor_status='FAIL')
    vals=[float(a[i,col]) for i in ix];checks=[np.all(sgn*a[i,col]>sgn*np.r_[a[i-r:i,col],a[i+1:i+r+1,col]]) for i in ix]
    checks += [all(lv['low']<=x<=lv['high'] for x in vals),np.isclose(np.mean(vals),lv['center'],rtol=1e-10,atol=1e-10)]
    return dict(d,anchor_status='VERIFIED' if all(checks) else 'FAIL',anchor1_price=vals[0],anchor2_price=vals[1],anchor_gap_pct=100*abs(vals[1]-vals[0])/lv['center'])


def replay_level(a,e,lv,atr,near_atr=2.,recent_bars=48):
    """Replay from birth, not window start. Gap resets all evidence (no bridging).
    Native last_ms is an upper bound; this audit does not extend original lifetime.
    'lost' refers to the previous polarity, not deletion; defense on new side clears it.
    """
    lo,hi,center=[float(lv[k]) for k in ('low','high','center')];birth=int(lv['known_ms']);end=int(lv['last_ms'])
    if not 0<lo<=center<=hi or end<birth:raise ValueError('Invalid level')
    base={k:lv[k] for k in KEY};base.update(center=center,low=lo,high=hi)
    rows=[];visits=[];pending=None;role=0;opposite=0;opcount=0;armed=0;away=0;away_side=0;lost=False
    contacts=defenses=crosses=flips=0;last_touch=last_def=None;prev_relation=0;prev_valid=False
    def finish(result,t):
        nonlocal pending
        visits.append(dict(pending,result=result,resolution_ms=t));pending=None
    ix=np.flatnonzero((e>=birth)&(e<=end));good=valid(a)
    for i in ix:
        t=int(e[i]);scale=atr[i]
        if not good[i] or (i>0 and e[i]-e[i-1]!=TF):
            if pending is not None:finish('CENSORED_GAP',t)
            role=opposite=opcount=armed=away=away_side=0;lost=False;prev_valid=False;prev_relation=0;last_touch=last_def=None
            rows.append(dict(base,close_ms=t,state='UNKNOWN',role='UNKNOWN',relation='UNKNOWN',distance_atr=np.nan,atr_pre=scale,age_hours=(t-birth)/3600000,contacts_pre=contacts,defenses_pre=defenses,crosses_pre=crosses,flips_pre=flips,last_touch_ms=None,last_defense_ms=None,lost=False));continue
        o,h,l,c=a[i,:4];rel=1 if c>hi else -1 if c<lo else 0
        # Birth close can set provisional polarity, but cannot test a newly formed level.
        if t==birth:
            role=rel;prev_relation=rel;prev_valid=True
        else:
            if prev_valid and rel and rel!=prev_relation:crosses+=1
            if role==0 and rel:role=rel
            elif rel and rel==-role:
                opcount=opcount+1 if opposite==rel else 1;opposite=rel
                if opcount>=2:
                    role=rel;flips+=1;lost=True;opcount=opposite=0;last_def=None;armed=away=away_side=0
            else:opcount=opposite=0
            resolved=False
            if pending is not None:
                side=1 if pending['approach']=='SUPPORT' else -1;sc=pending['atr_pre'];age=(t-pending['touch_ms'])//TF
                if rel==-side and prev_valid and prev_relation==-side:
                    finish('BREAK_ACCEPTED',t);resolved=True
                elif (side==1 and c>=hi+.5*sc) or (side==-1 and c<=lo-.5*sc):
                    finish('DEFENSE',t);resolved=True;defenses+=1;last_def=t
                    if role==side:lost=False
                elif age>=4:finish('TIMEOUT',t);resolved=True
            hit=l<=hi and h>=lo
            if armed and prev_valid and prev_relation==armed and pending is None and not resolved and hit and np.isfinite(scale) and scale>0:
                # A gap opening beyond opposite edge is not an observed touch from the armed side.
                if (armed==1 and o>=lo) or (armed==-1 and o<=hi):
                    pending=dict(base,touch_ms=t,approach='SUPPORT' if armed==1 else 'RESISTANCE',age_hours=(t-birth)/3600000,atr_pre=float(scale));contacts+=1;last_touch=t
                armed=away=away_side=0
            elif hit or not rel:armed=away=away_side=0
            elif np.isfinite(scale) and scale>0:
                separated=(l>hi and c>=hi+.5*scale) if rel==1 else (h<lo and c<=lo-.5*scale)
                if separated:
                    away=away+1 if away_side==rel else 1;away_side=rel;armed=rel if away>=2 else 0
                else:armed=away=away_side=0
            else:armed=away=away_side=0
            prev_relation=rel;prev_valid=True
        distance=max(lo-c,c-hi,0)/scale if np.isfinite(scale) and scale>0 else np.nan
        if not np.isfinite(distance):state='UNKNOWN'
        elif distance>near_atr:state='DORMIDO'
        elif lost:state='PERDIDO'
        elif last_def is not None and t-last_def<=recent_bars*TF and role==rel:state='ACTIVO'
        else:state='OBSERVACION'
        rows.append(dict(base,close_ms=t,state=state,role='SUPPORT' if role==1 else 'RESISTANCE' if role==-1 else 'UNKNOWN',relation='ABOVE' if rel==1 else 'BELOW' if rel==-1 else 'INSIDE',distance_atr=distance,atr_pre=scale,age_hours=(t-birth)/3600000,contacts_pre=contacts,defenses_pre=defenses,crosses_pre=crosses,flips_pre=flips,last_touch_ms=last_touch,last_defense_ms=last_def,lost=lost))
    if pending is not None:finish('CENSORED_END',min(end,int(e[ix[-1]])))
    return rows,visits


def audit(a,e,levels,near_atr=2.,recent_bars=48):
    if len(a)!=len(e) or (len(e)>1 and not np.all(np.diff(e)==TF)):raise ValueError('Expected contiguous time grid with explicit NaN gaps')
    if levels.duplicated(KEY).any():raise ValueError('Duplicate levels')
    atr=pre_atr(a);rows=[];visits=[];anchors=[]
    for lv in levels.to_dict('records'):
        anchors.append({**{k:lv[k] for k in KEY},**anchor_audit(a,e,lv)})
        r,v=replay_level(a,e,lv,atr,near_atr,recent_bars);rows.extend(r);visits.extend(v)
    return pd.DataFrame(rows,columns=STATE_COLUMNS),pd.DataFrame(visits,columns=VISIT_COLUMNS),pd.DataFrame(anchors,columns=KEY+['anchor_status','anchor_gap_bars','anchor1_price','anchor2_price','anchor_gap_pct'])


def visit_stats(visits,start,dev_end,end):
    """No crossing split. Censor at period end; by-instant descriptive weights."""
    v=visits[visits.touch_ms.gt(start)&visits.touch_ms.le(end)].copy();v['period']=np.where(v.touch_ms.le(dev_end),'DEV','CHECK')
    v['age_bin']=pd.cut(v.age_hours,[-np.inf,24,80,np.inf],labels=['0–24h','24–80h','>80h'])
    boundary=np.where(v.period.eq('DEV'),dev_end,end)
    v.loc[v.resolution_ms.isna()|v.resolution_ms.gt(boundary),'result']='CENSORED_BOUNDARY'
    rows=[]
    for cols in [['method','period'],['method','period','approach','age_bin']]:
        for key,g in v.groupby(cols,observed=True):
            q=g[g.result.isin(['DEFENSE','BREAK_ACCEPTED','TIMEOUT'])];d=q.result.eq('DEFENSE');inst=q.assign(d=d.astype(float)).groupby(['symbol','touch_ms']).d.mean()
            rows.append(dict(zip(cols,key),n=len(g),evaluable=len(q),censored=len(g)-len(q),defenses=int(d.sum()),breaks=int(q.result.eq('BREAK_ACCEPTED').sum()),timeouts=int(q.result.eq('TIMEOUT').sum()),defense_pct=100*d.mean() if len(q) else np.nan,defense_by_instant_pct=100*inst.mean() if len(inst) else np.nan,instants=len(inst),days=q.touch_ms.floordiv(86400000).nunique()))
    return pd.DataFrame(rows),v


def snapshot(states,t):
    return states[states.close_ms.eq(t)].copy()


def representatives(s,n=3,include_lost=False):
    """As-of selection; non-transitive overlap suppression within role. No future rank."""
    q=s[s.state.isin(['ACTIVO','OBSERVACION']+(['PERDIDO'] if include_lost else []))].copy()
    q['priority']=q.state.map({'ACTIVO':0,'OBSERVACION':1,'PERDIDO':2})
    q=q.sort_values(['priority','distance_atr','method','level_id']);keep=[]
    for _,g in q.groupby('role'):
        chosen=[]
        for r in g.itertuples():
            if any(max(r.low,p.low)<=min(r.high,p.high) for p in chosen):continue
            chosen.append(r);keep.append(r.Index)
            if len(chosen)>=n:break
    return q.loc[keep].drop(columns='priority')


def level_metrics(states,start,end):
    """Per-level descriptive changes within (start,end], including dormant levels."""
    rows=[]
    for key,g in states.groupby(KEY,sort=False):
        g=g.sort_values('close_ms');q=g[g.close_ms.gt(start)&g.close_ms.le(end)]
        if q.empty:continue
        prev=g[g.close_ms.le(start)];last=q.iloc[-1];base=prev.iloc[-1] if len(prev) else None
        counts={k.replace('_pre','_window'):int(last[k]-(base[k] if base is not None else 0)) for k in ['contacts_pre','defenses_pre','crosses_pre','flips_pre']}
        rows.append(dict(zip(KEY,key),**counts,observations=len(q),active_bars=int(q.state.eq('ACTIVO').sum()),dormant_bars=int(q.state.eq('DORMIDO').sum()),unknown_bars=int(q.state.eq('UNKNOWN').sum()),last_state=last.state,last_role=last.role,last_observed_ms=last.close_ms))
    return pd.DataFrame(rows,columns=KEY+['contacts_window','defenses_window','crosses_window','flips_window','observations','active_bars','dormant_bars','unknown_bars','last_state','last_role','last_observed_ms'])

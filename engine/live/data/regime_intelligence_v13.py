"""V1.3-A experimental descriptive regimes, based on 24 closed BTC prices.
No learned thresholds, no predicted return, no trade authorization.
"""
import math
import numpy as np
from engine.live.data.market_intelligence_v1 import TF,MIN
from engine.live.data.market_intelligence_v12 import num

CORE=('1h','4h','1D')
UNKNOWN='N/D'

def frame(r,tf):
    t=r.get('close_ms');step=TF[tf]*MIN
    result=dict(direction=0,state=UNKNOWN,phase=UNKNOWN,valid=False,close_ms=t,trend_strength=None,efficiency=None,return_6=None,return_23=None,vol_ratio=None,breadth=None,breadth_momentum=None,relative_volume=None,intensity=None,exhaustion_score=None,coverage_pct=num(r.get('coverage_pct')))
    if t is None or r.get('pilot'):return result
    series={x['close_ms']:x for x in r.get('series',[]) if x.get('close_ms') is not None and x['close_ms']<=t}
    seq=[series.get(t-i*step,{}) for i in range(23,-1,-1)]
    p=[num(x.get('btc_price')) for x in seq];b=num(r.get('breadth'));rv=num(r.get('median_relative_volume'));med=num(r.get('median_return_pct'));cov=result['coverage_pct']
    if all(x is not None and x>0 for x in p):
        p=np.array(p);ret=np.diff(np.log(p));r6=100*(p[-1]/p[-7]-1);r23=100*(p[-1]/p[0]-1);eff=abs(ret.sum())/max(abs(ret).sum(),1e-12)
        # RMS return, recent six bars versus preceding 17 (disjoint).
        past=float(np.sqrt(np.mean(ret[:-6]**2)));recent=float(np.sqrt(np.mean(ret[-6:]**2)));vr=recent/past if past>0 else None
        result.update(return_6=float(r6),return_23=float(r23),efficiency=float(eff),trend_strength=100*float(eff),vol_ratio=vr)
    else:return result
    old=[num(x.get('breadth')) for x in seq[-4:-1]]
    result.update(breadth=b,relative_volume=rv)
    if cov is None or cov<95 or any(x is None for x in [b,rv,med,*old,vr]):return result
    momentum=b-float(np.mean(old));result['breadth_momentum']=momentum
    # Trend is not just the latest candle. Participation confirms it; symmetric thresholds.
    d=1 if r23>0 and eff>=.15 and b>=55 else -1 if r23<0 and eff>=.15 and b<=45 else 0
    # Deterioration of participation and shorter price impulse against longer direction.
    trend_sign=1 if r23>0 else -1 if r23<0 else 0
    weakening=max(0.,-trend_sign*momentum);ex=min(100.,2*weakening+(35 if trend_sign*r6<0 else 0)+(15 if vr<.8 else 0)) if trend_sign else 0.
    phase='TRANSITION';state='MIXED'
    if vr<=.75 and rv<=.85 and eff<=.30:phase='COMPRESSION'
    elif trend_sign and trend_sign*r6<0 and -trend_sign*momentum>=8:phase='RECOVERY' if trend_sign<0 else 'CONTRACTION'
    elif trend_sign and ex>=40:phase='EXHAUSTION_CANDIDATE'
    elif d and vr>=1.2 and rv>=1.2 and d*med>0 and d*momentum>=0:phase='EXPANSION'
    elif d:phase='PERSISTENCE'
    if d:state='BULLISH' if d>0 else 'BEARISH'
    result.update(direction=d,state=state,phase=phase,valid=True,intensity=(abs(b-50)*2+100*eff)/2,exhaustion_score=ex)
    return result

def global_state(frames):
    v=[x for x in frames.values() if x['valid']];core=[frames[k] for k in CORE];out=dict(state=UNKNOWN,direction=0,phase=UNKNOWN,alignment=100*sum(x['direction'] for x in v)/len(v) if v else None,valid_frames=len(v),intensity=None,divergence=bool(any(x['direction']>0 for x in v) and any(x['direction']<0 for x in v)) if v else None)
    if not all(x['valid'] for x in core):return out
    ds=[x['direction'] for x in core];d=1 if ds.count(1)>=2 else -1 if ds.count(-1)>=2 else 0
    phase='TRANSITION';state='MIXED'
    if d:
        state='BULLISH' if d>0 else 'BEARISH';h=core[0]
        if h['direction']==-d or h['phase'] in ('RECOVERY','CONTRACTION'):phase='RECOVERY' if d<0 else 'CONTRACTION'
        elif any(x['phase']=='EXHAUSTION_CANDIDATE' for x in core[:2]):phase='EXHAUSTION_CANDIDATE'
        elif sum(x['phase']=='EXPANSION' and x['direction']==d for x in core)>=2:phase='EXPANSION'
        else:phase='PERSISTENCE'
    elif sum(x['phase']=='COMPRESSION' for x in core)>=2:phase='COMPRESSION'
    out.update(state=state,direction=d,phase=phase,intensity=sum(x['intensity'] for x in core)/3);return out

def evaluate(rows):
    frames={tf:frame(rows.get(tf,{}),tf) for tf in TF};return {'frames':frames,'global':global_state(frames)}

def historical_rows(ctx,t):
    rows=ctx.rows(t)
    for tf,r in rows.items():
        if not r:continue
        step=TF[tf]*MIN;c=r['close_ms'];r['series']=[dict(ctx.frames[tf].get(x,{}),close_ms=x) for x in range(c-23*step,c+1,step)]
    return rows

def lifecycle(samples,step=5*MIN):
    """Persistence of sampled states only; gap/unknown resets. Direction flips are candidates."""
    last=None;prev=None;start=None;out=[]
    for t,r in samples:
        g=r['global'];key=(g['state'],g['phase']);event=None
        if g['state']==UNKNOWN:start=None;prev=None
        elif prev is None or last is None or t-last!=step:start=t;prev=key
        elif key!=prev:
            event=' / '.join(prev)+' → '+' / '.join(key);start=t;prev=key
        out.append(dict(time_ms=t,state=g['state'],phase=g['phase'],alignment=g['alignment'],intensity=g['intensity'],persistence_min=(t-start)/MIN if start is not None else None,transition=event));last=t
    return out

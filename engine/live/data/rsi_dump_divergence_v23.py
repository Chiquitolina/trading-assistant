"""LONG offline sibling. Legacy storage field names retained for compatibility; h1/h2 are L1/L2, pump_pct is dump magnitude, positive extension is a lower low. No price transformation."""
import numpy as np
from engine.live.data.rsi_pump_divergence_v2 import Rules,STEP,HORIZONS,HIGHER_WARMUP,valid_ohlcv

def scan_long(bars,ends,tf,rules=Rules()):
    """Causal inverse: first RSI low confirmed, second price low provisional."""
    if len(bars)!=len(ends): raise ValueError('length')
    if not len(bars): return []
    if np.any(np.diff(ends)!=tf*STEP): raise ValueError('noncontiguous time index')
    r=bars[:,6];h=bars[:,1];l=bars[:,2];c=bars[:,3];q=bars[:,5]
    ok=valid_ohlcv(bars)&np.isfinite(r)&(r>=0)&(r<=100)
    # Candidate anchors are RSI local lows and have one right close.
    piv=np.zeros(len(r),dtype=bool)
    piv[1:-1]=ok[:-2]&ok[1:-1]&ok[2:]&(r[1:-1]<=r[:-2])&(r[1:-1]<r[2:])&(r[1:-1]<=100-rules.extreme)
    # Iterate only forward windows after possible anchors, not all pairs.
    candidates=set()
    for j in np.flatnonzero(piv): candidates.update(range(j+rules.min_gap,min(len(r),j+rules.max_gap+1)))
    active=[];used=set();events=[]
    def emit(e,k,i):
        events.append(dict(e,stage=k,signal_i=int(i),close_ms=int(ends[i]),signal_price=float(c[i]) if ok[i] else None,signal_rsi=float(r[i]) if ok[i] else None))
    # Include subsequent bars for state transitions, even if outside candidate windows.
    timeline=sorted(candidates|{i+d for i in candidates for d in range(1,6) if i+d<len(r)})
    for i in timeline:
        keep=[]
        for e,confirmed,rejected in active:
            age=i-e['h2_i']
            if not ok[i]: emit(e,'GAP',i);continue
            if age<=2 and l[i]<=e['h2_price'] and not confirmed:
                emit(e,'INVALIDATED',i);used.discard(e['h1_i']);continue
            if age==1: emit(e,'CONFIRM_1',i)
            if age==2: emit(e,'CONFIRM_2',i);confirmed=True
            if not rejected and c[i]>e['h2_high']:
                emit(e,'REJECTION',i);rejected=True
            if age<5 and not (confirmed and rejected): keep.append((e,confirmed,rejected))
        active=keep
        if i not in candidates or not ok[i]: continue
        # Only use evidence through i. Baseline 60 minutes, strictly before H1.
        for j in range(max(1,i-rules.max_gap),i-rules.min_gap+1)[::-1]:
            if not piv[j] or j in used or not ok[j-1:i+1].all(): continue
            # Higher TFs require sufficient causal RSI warmup; legacy unchanged.
            if tf>15 and (j<HIGHER_WARMUP or not ok[j-HIGHER_WARMUP:j].all()): continue
            if l[i]>=l[j]*(1-rules.extension/100) or r[i]-r[j]<rules.delta: continue
            if np.max(r[j+1:i])-r[j]<rules.dip: continue
            # A forming second RSI swing must be falling or flat at H2, not merely a rising RSI.
            if r[i]>r[i-1] or l[i]>=np.min(l[j+1:i]): continue
            n=max(1,60//tf); start=j-n
            if start<0 or not ok[start:j].all(): continue
            base=float(np.max(h[start:j]));pump=100*(1-l[i]/base)
            if pump<rules.pump: continue
            e=dict(direction="LONG",tf=tf,h1_i=int(j),h2_i=int(i),h1_ms=int(ends[j]),h2_ms=int(ends[i]),h1_price=float(l[j]),h2_price=float(l[i]),h2_high=float(h[i]),h1_rsi=float(r[j]),h2_rsi=float(r[i]),delta_rsi=float(r[i]-r[j]),extension_pct=float(100*(1-l[i]/l[j])),pump_pct=float(pump),base_price=base,base_ms=int(ends[start+int(np.argmax(h[start:j]))]),rsi_dip=float(np.max(r[j+1:i])-r[j]),pullback_pct=float(100*(np.max(h[j+1:i])/l[j]-1)),gap_bars=int(i-j))
            for mins in (15,30,60,120):
                k=j-max(1,mins//tf);e[f'pump_{mins}m_pct']=float(100*(1-l[i]/np.max(h[k:j]))) if k>=0 and ok[k:j].all() else None
            e['relative_quote_volume']=float(q[i]/np.mean(q[i-20:i])) if i>=20 and ok[i-20:i].all() and np.mean(q[i-20:i])>0 else None
            e['ma25_distance_pct']=float(100*(1-c[i]/np.mean(c[i-24:i+1]))) if i>=24 and ok[i-24:i+1].all() else None
            used.add(j);emit(e,'FORMATION',i);active.append((e,False,False));break
    return events

def excursions_long(grid,origin,close_ms,end_ms,delay=0,horizons=HORIZONS):
    """LONG excursions from next 1m open (optimistic time), or skip one full bar.
    Strictly no signal candle, no invented fills, no TP/SL ordering inference."""
    i=(close_ms-origin)//STEP+delay;limit=(end_ms-origin)//STEP
    if close_ms%STEP or i<0: raise ValueError("Invalid entry timestamp")
    out=[]
    for n in horizons:
        part=grid[i:i+n];row=dict(delay_bars=delay,horizon_min=n,entry_open_ms=int(origin+i*STEP))
        if i+n>limit or len(part)!=n or not valid_ohlcv(part).all(): row['status']='CENSORED'
        else:
            p=float(part[0,0]);row.update(status='OK',entry_price=p,mfe_pct=float(max(0,100*(part[:,1].max()/p-1))),mae_pct=float(max(0,100*(1-part[:,2].min()/p))),return_pct=float(100*(part[-1,3]/p-1)))
        out.append(row)
    return out

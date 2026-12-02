"""Offline causal pump divergence research. Timestamps are exclusive candle closes in UTC."""
from dataclasses import dataclass
import numpy as np

STEP=60_000
LEGACY_TFS=(1,3,5,15)
TFS=LEGACY_TFS+(30,60,240,1440)
HIGHER_HORIZONS=(120,240,480,1440)
HIGHER_WARMUP=50
HORIZONS=(1,2,3,5,10,15,30,60)
TARGETS=(.1,.2,.3,.5,1.,2.,3.)

@dataclass(frozen=True)
class Rules:
    extreme: float=85.
    pump: float=2.
    delta: float=3.
    extension: float=.1
    dip: float=3.
    min_gap: int=2
    max_gap: int=20
    def __post_init__(self):
        if not (50<=self.extreme<=100 and self.pump>0 and self.delta>0 and self.extension>0 and self.dip>0 and 2<=self.min_gap<=self.max_gap):
            raise ValueError('Invalid rules')

def valid_ohlcv(a):
    return np.isfinite(a[:,:6]).all(axis=1)&(a[:,:4]>0).all(axis=1)&(a[:,4:6]>=0).all(axis=1)&(a[:,1]>=np.maximum(a[:,0],a[:,3]))&(a[:,2]<=np.minimum(a[:,0],a[:,3]))&(a[:,1]>=a[:,2])

def wilder(close,period=6):
    result=np.full(len(close),np.nan); prev=np.nan; n=0; gain=loss=0.
    for i,c in enumerate(close):
        if not np.isfinite(c) or c<=0: prev=np.nan;n=0;gain=loss=0.;continue
        if not np.isfinite(prev): prev=c;continue
        d=c-prev;prev=c;g=max(d,0.);l=max(-d,0.)
        if n<period:
            gain+=g;loss+=l;n+=1
            if n<period: continue
            gain/=period;loss/=period
        else: gain=(gain*(period-1)+g)/period;loss=(loss*(period-1)+l)/period
        result[i]=50. if gain==loss==0 else 100. if loss==0 else 100.-100./(1.+gain/loss)
    return result

def aggregate(grid,origin,tf):
    """Only aligned, complete closed groups; gaps invalidate the entire group."""
    if tf not in TFS or origin%STEP or grid.ndim!=2 or grid.shape[1]!=7: raise ValueError('Invalid input')
    offset=(-origin//STEP)%tf; n=(len(grid)-offset)//tf
    a=grid[offset:offset+n*tf].reshape(n,tf,7)
    out=np.full((n,7),np.nan)
    if n:
        good=valid_ohlcv(a.reshape(-1,7)).reshape(n,tf).all(axis=1)
        g=a[good];out[good,:6]=np.column_stack((g[:,0,0],g[:,:,1].max(axis=1),g[:,:,2].min(axis=1),g[:,-1,3],g[:,:,4].sum(axis=1),g[:,:,5].sum(axis=1)))
        # 1m preserves original V351 RSI; higher TF is independently warmed Wilder.
        out[:,6]=np.where(good,a[:,0,6],np.nan) if tf==1 else wilder(out[:,3])
    ends=origin+(offset+(np.arange(n)+1)*tf)*STEP
    return out,ends

def scan(bars,ends,tf,rules=Rules()):
    """H1 confirmed with one right close; H2 provisional at its own close.
    One active formation per H1; invalidation by a new high rearms H1.
    No retrospective labels. A confirmed H1 is not reused.
    CONFIRM_1/2 require no equal/higher H2 high over respective right bars.
    REJECTION is first closed break below H2 low, within five bars.
    INVALIDATION records first equal/higher high (before CONFIRM_2) or gap.
    """
    if len(bars)!=len(ends): raise ValueError('length')
    if not len(bars): return []
    if np.any(np.diff(ends)!=tf*STEP): raise ValueError('noncontiguous time index')
    r=bars[:,6];h=bars[:,1];l=bars[:,2];c=bars[:,3];q=bars[:,5]
    ok=valid_ohlcv(bars)&np.isfinite(r)&(r>=0)&(r<=100)
    # Candidate anchors are RSI local highs and have one right close.
    piv=np.zeros(len(r),dtype=bool)
    piv[1:-1]=ok[:-2]&ok[1:-1]&ok[2:]&(r[1:-1]>=r[:-2])&(r[1:-1]>r[2:])&(r[1:-1]>=rules.extreme)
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
            if age<=2 and h[i]>=e['h2_price'] and not confirmed:
                emit(e,'INVALIDATED',i);used.discard(e['h1_i']);continue
            if age==1: emit(e,'CONFIRM_1',i)
            if age==2: emit(e,'CONFIRM_2',i);confirmed=True
            if not rejected and c[i]<e['h2_low']:
                emit(e,'REJECTION',i);rejected=True
            if age<5 and not (confirmed and rejected): keep.append((e,confirmed,rejected))
        active=keep
        if i not in candidates or not ok[i]: continue
        # Only use evidence through i. Baseline 60 minutes, strictly before H1.
        for j in range(max(1,i-rules.max_gap),i-rules.min_gap+1)[::-1]:
            if not piv[j] or j in used or not ok[j-1:i+1].all(): continue
            # Higher TFs require sufficient causal RSI warmup; legacy unchanged.
            if tf>15 and (j<HIGHER_WARMUP or not ok[j-HIGHER_WARMUP:j].all()): continue
            if h[i]<=h[j]*(1+rules.extension/100) or r[j]-r[i]<rules.delta: continue
            if r[j]-np.min(r[j+1:i])<rules.dip: continue
            # A forming second RSI swing must be rising or flat at H2, not merely a falling RSI.
            if r[i]<r[i-1] or h[i]<=np.max(h[j+1:i]): continue
            n=max(1,60//tf); start=j-n
            if start<0 or not ok[start:j].all(): continue
            base=float(np.min(l[start:j]));pump=100*(h[i]/base-1)
            if pump<rules.pump: continue
            e=dict(tf=tf,h1_i=int(j),h2_i=int(i),h1_ms=int(ends[j]),h2_ms=int(ends[i]),h1_price=float(h[j]),h2_price=float(h[i]),h2_low=float(l[i]),h1_rsi=float(r[j]),h2_rsi=float(r[i]),delta_rsi=float(r[j]-r[i]),extension_pct=float(100*(h[i]/h[j]-1)),pump_pct=float(pump),base_price=base,base_ms=int(ends[start+int(np.argmin(l[start:j]))]),rsi_dip=float(r[j]-np.min(r[j+1:i])),pullback_pct=float(100*(1-np.min(l[j+1:i])/h[j])),gap_bars=int(i-j))
            for mins in (15,30,60,120):
                k=j-max(1,mins//tf);e[f'pump_{mins}m_pct']=float(100*(h[i]/np.min(l[k:j])-1)) if k>=0 and ok[k:j].all() else None
            e['relative_quote_volume']=float(q[i]/np.mean(q[i-20:i])) if i>=20 and ok[i-20:i].all() and np.mean(q[i-20:i])>0 else None
            e['ma25_distance_pct']=float(100*(c[i]/np.mean(c[i-24:i+1])-1)) if i>=24 and ok[i-24:i+1].all() else None
            used.add(j);emit(e,'FORMATION',i);active.append((e,False,False));break
    return events

def excursions(grid,origin,close_ms,end_ms,delay=0,horizons=HORIZONS):
    """SHORT excursions from next 1m open (optimistic time), or skip one full bar.
    Strictly no signal candle, no invented fills, no TP/SL ordering inference."""
    i=(close_ms-origin)//STEP+delay;limit=(end_ms-origin)//STEP
    if close_ms%STEP or i<0: raise ValueError("Invalid entry timestamp")
    out=[]
    for n in horizons:
        part=grid[i:i+n];row=dict(delay_bars=delay,horizon_min=n,entry_open_ms=int(origin+i*STEP))
        if i+n>limit or len(part)!=n or not valid_ohlcv(part).all(): row['status']='CENSORED'
        else:
            p=float(part[0,0]);row.update(status='OK',entry_price=p,mfe_pct=float(max(0,100*(1-part[:,2].min()/p))),mae_pct=float(max(0,100*(part[:,1].max()/p-1))),return_pct=float(100*(1-part[-1,3]/p)))
        out.append(row)
    return out

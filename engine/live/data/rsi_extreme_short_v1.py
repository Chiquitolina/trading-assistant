"""Extreme RSI short research, V1. Closed candles only; no order API."""
from dataclasses import dataclass, asdict
import math

STEP = 60_000

@dataclass(frozen=True)
class Rules:
    extreme: float = 97.
    floor: float = 95.
    min_pump_pct: float = .5
    extension_pct: float = .15
    tolerance: float = .5
    dip: float = .3
    min_separation: int = 2
    max_age: int = 20
    def __post_init__(self):
        if not (0 < self.floor <= self.extreme <= 100 and self.min_pump_pct > 0 and self.extension_pct > 0 and self.tolerance >= 0 and self.dip > 0 and 2 <= self.min_separation < self.max_age):
            raise ValueError('Invalid rules')

@dataclass(frozen=True)
class Bar:
    close_ms: int
    open: float
    high: float
    low: float
    close: float
    rsi: float
    def valid(self):
        return (self.close_ms % STEP == 0 and all(math.isfinite(x) for x in (self.open,self.high,self.low,self.close,self.rsi)) and 0 <= self.rsi <= 100 and min(self.open,self.low,self.close)>0 and self.high>=max(self.open,self.close) and self.low<=min(self.open,self.close))

class Detector:
    """One episode per observed upcross. No future pivots; no retroactive triggers.
    High reference is frozen at first extreme. RSI reference may update only
    before formation, and refers to a previous closed bar, not current high.
    """
    def __init__(self, rules=Rules()):
        self.rules=rules; self.reset()
    def reset(self):
        self.prev=None; self.recent=[]; self.ep=None
    def step(self, b):
        if not b.valid(): self.reset(); return []
        if self.prev and b.close_ms != self.prev.close_ms+STEP: self.reset()
        r=self.rules; p=self.prev; e=self.ep; out=[]
        def emit(kind, **extra):
            out.append(dict(kind=kind, close_ms=b.close_ms, price=b.close,rsi=b.rsi,episode_ms=e['start'],anchor_high=e['high'],anchor_rsi=e['peak'],**extra))
        if e and (b.close_ms-e['start'] > r.max_age*STEP or b.rsi<70):
            # Rejection below 70 can itself be informative; process before resetting.
            if b.close_ms-e['start'] > r.max_age*STEP: self.ep=e=None
        if e is None and p and p.rsi<r.extreme<=b.rsi:
            base=min(x.low for x in self.recent[-10:]) if len(self.recent)>=5 else None
            e=self.ep=dict(start=b.close_ms, high=b.high,peak=b.rsi,peak_ms=b.close_ms,base=base, formed=False,rejected=False, dip_seen=False,formation_ms=None,formation_low=None)
            emit('EXTREME')
        elif e:
            age=(b.close_ms-e['start'])//STEP
            pump=100*(b.high/e['base']-1) if e['base'] else None
            extension=100*(b.high/e['high']-1)
            # A dip must already have been observed; distinguish plateau from double top.
            if p.rsi <= e['peak']-r.dip: e['dip_seen']=True
            if not e['formed'] and b.rsi>e['peak']+r.tolerance:
                e['peak']=b.rsi; e['peak_ms']=b.close_ms; e['high']=b.high; e['dip_seen']=False
            elif (not e['formed'] and age>=r.min_separation and b.close_ms-e['peak_ms']>=r.min_separation*STEP and b.rsi>=r.floor and all(x.rsi>=r.floor for x in self.recent[-2:]) and b.rsi<=e['peak']+r.tolerance and pump is not None and pump>=r.min_pump_pct and extension>=r.extension_pct):
                if e['dip_seen'] and b.rsi>p.rsi: family='DOUBLE_TOP' if abs(b.rsi-e['peak'])<=r.tolerance else 'LOWER_HIGH_PROVISIONAL'
                elif abs(b.rsi-e['peak'])<=r.tolerance and abs(p.rsi-e['peak'])<=r.tolerance: family='PLATEAU_EXTENSION'
                else: family=None
                if family:
                    e.update(formed=True,formation_ms=b.close_ms,formation_low=b.low,family=family)
                    emit('FORMATION',family=family,pump_pct=pump,extension_pct=extension,age_bars=age)
            elif e['formed'] and not e['rejected'] and b.close_ms>e['formation_ms']:
                if b.rsi>e['peak']+r.tolerance: self.ep=None
                elif b.close < e['formation_low'] or (b.close<b.open and b.rsi<p.rsi and b.rsi<r.floor):
                    e['rejected']=True
                    emit('REJECTION',family=e['family'],formation_ms=e['formation_ms'])
            if b.rsi<70: self.ep=None
        self.prev=b; self.recent=(self.recent+[b])[-10:]
        return out

@dataclass(frozen=True)
class Policy:
    name: str
    trigger: str
    offset_pct: float
    tp_pct: float=.3
    sl_pct: float=.5
    ttl: int=2
    horizon: int=5
    cost_pct: float=.12
    delay: int=1
    def __post_init__(self):
        if self.trigger not in ('EXTREME','FORMATION','REJECTION') or self.offset_pct<0 or min(self.tp_pct,self.sl_pct)<=0 or self.ttl<1 or self.horizon<1 or self.delay<0 or self.cost_pct<0: raise ValueError('Invalid policy')

POLICIES=(Policy('A_EXTREME_LIMIT','EXTREME',.15),Policy('B_FORMATION_LIMIT','FORMATION',.15),Policy('C_REJECTION_LIMIT','REJECTION',.15),Policy('D_FORMATION_FAR','FORMATION',.30))

def simulate(grid, i, policy, end):
    """OHLC scenario, not fill evidence. i=signal bar. Skip delay entire bars.
    Require strict penetration, not touch. Fill price fixed at limit; no TP on
    fill candle; SL on fill candle pessimistically. Gap => censored. End exclusive.
    """
    limit=float(grid[i][3])*(1+policy.offset_pct/100)
    tp=limit*(1-policy.tp_pct/100); sl=limit*(1+policy.sl_pct/100)
    start=i+1+policy.delay
    def result(status,j,**kw): return dict(status=status,end_i=j,limit=limit,**kw)
    def valid(j):
        if j>=min(end,len(grid)): return False
        o,h,l,c=grid[j][:4]
        return all(math.isfinite(float(x)) for x in (o,h,l,c)) and min(o,l,c)>0 and h>=max(o,c) and l<=min(o,c)
    for j in range(start,start+policy.ttl):
        if not valid(j): return result('CENSORED',min(j,end-1))
        if grid[j][1]>limit: break
    else: return result('EXPIRED',start+policy.ttl-1)
    fill=j
    def closed(reason,k,exit_price):
        return result(reason,k,fill_i=fill,exit_price=float(exit_price),net_pct=100*(1-float(exit_price)/limit)-policy.cost_pct)
    if grid[fill][1]>=sl: return closed('SL_FILL_BAR',fill,max(sl,grid[fill][0]))
    # horizon includes fill candle; do not credit its low.
    for k in range(fill+1,fill+policy.horizon):
        if not valid(k): return result('CENSORED_FILLED',min(k,end-1),fill_i=fill)
        o,h,l,c=grid[k][:4]
        if h>=sl: return closed('SL',k,max(sl,o))
        if l<=tp: return closed('TP',k,tp)
    k=fill+policy.horizon-1
    return closed('TIME',k,grid[k][3])

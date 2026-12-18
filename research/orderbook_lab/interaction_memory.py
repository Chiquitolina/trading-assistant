"""V1.10 sampled-bin interaction detector. Research only.
Input frames (recv_ns, mid, {price_bin: qty}), signed tape (ns, price, delta).
The source combines both book sides. Side is inferred from mid at creation.
"""
from dataclasses import dataclass
import pandas as pd

COLS = ['signal_ns','family','side','price','episode','stage','qty','executed','refill']

@dataclass
class Level:
    id: int
    side: int
    born: int
    last_large: int
    qty: float
    peak: float
    persistent: bool = False
    approached: bool = False
    touch: int | None = None
    executed: float = 0.
    refill: float = 0.
    absorbed: bool = False
    reacted: bool = False
    away: bool = False

def detect(frames, tape, gaps, bin_usd=2, min_qty=10, min_age=10,
           approach_bps=3, min_exec=1, refill_ratio=.3, window=15,
           memory_seconds=20, max_sample_gap=2):
    if bin_usd <= 0 or min_qty <= 0 or min_age < 0 or window <= 0 or memory_seconds <= 0:
        raise ValueError('Invalid detector parameters')
    states = {}; out = []; prev = None; j = 0; serial = 0
    trades = list(tape.sort_values('ns', kind='stable').itertuples(index=False))
    gaps = sorted(gaps); gi = 0
    for t, mid, levels in frames:
        t = int(t)
        if prev is not None and t <= prev:
            raise ValueError('Frames must have strictly increasing timestamps')
        reset = prev is None or t-prev > max_sample_gap*1e9
        while gi < len(gaps) and gaps[gi] <= t:
            if prev is None or gaps[gi] > prev: reset = True
            gi += 1
        if reset: states.clear()
        flow = {}
        while j < len(trades) and trades[j].ns <= t:
            r = trades[j]; j += 1
            if not reset and r.ns > prev and r.delta != 0:
                key = (1 if r.delta < 0 else -1, round(r.price/bin_usd)*bin_usd)
                flow[key] = flow.get(key, 0.) + abs(float(r.delta))
        for p, q in sorted(levels.items()):
            side = 1 if p < mid else -1
            if q < min_qty or abs(p-mid) <= bin_usd/2: continue
            key = (side, p)
            if key not in states:
                serial += 1
                states[key] = Level(serial, side, t, t, q, q)
                s = states[key]
                out.append((t,'',side,p,s.id,'DETECTED',q,0.,0.))
        keep = {}
        for key, s in sorted(states.items()):
            side, p = key
            dist = side*(mid-p)/mid*10000
            q = float(levels.get(p, 0.))
            def emit(stage, family='', direction=None):
                out.append((t,family,side if direction is None else direction,p,s.id,
                            stage,q,s.executed,s.refill))
            if t-s.last_large > memory_seconds*1e9:
                emit('EXPIRED'); continue
            # Crossing is only a price-cross proxy; a missing bin may be outside the band.
            if dist < -bin_usd/mid*10000:
                if s.approached and prev is not None:
                    emit('BREAK_PROXY','price_cross',-side)
                else: emit('INVALIDATED')
                continue
            if q >= min_qty: s.last_large = t
            s.peak = max(s.peak, q)
            if not s.persistent and t-s.born >= min_age*1e9 and q >= min_qty:
                s.persistent = True; emit('PERSISTENT')
            if s.persistent and 0 <= dist <= approach_bps and not s.approached:
                s.approached = True; emit('APPROACH')
            amount = flow.get(key, 0.)
            if s.approached and abs(dist) <= approach_bps and amount > 0:
                if s.reacted and s.away:
                    s.touch = t; s.executed = 0.; s.refill = 0.
                    s.absorbed = False; s.reacted = False; s.away = False
                    emit('RETEST','liquidity_retest')
                elif s.touch is None or t-s.touch > window*1e9:
                    s.touch = t; s.executed = 0.; s.refill = 0.
                    s.absorbed = False; s.reacted = False; s.away = False
                    emit('TOUCH')
                s.executed += amount
                s.refill += min(amount, max(0., q-s.qty))
                if not s.absorbed and s.executed >= min_exec and s.refill >= refill_ratio*s.executed and s.refill > 0:
                    s.absorbed = True; emit('ABSORPTION_PROXY','absorption_reversal')
            if s.absorbed and not s.reacted and dist >= approach_bps+2:
                s.reacted = True; s.away = True; emit('REACTION')
            s.qty = q
            keep[key] = s
        states = keep; prev = t
    return pd.DataFrame(out, columns=COLS)

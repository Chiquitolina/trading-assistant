"""Directional preselection using closed 1m bars; no orders or detector changes."""
import math
from engine.live.data.rsi_market_pump_watch_v1 import WINDOWS, STEP, watch_rows


def dump_windows(bars, rsi6):
    """Largest ordered high -> later low, measured relative to high.

    No same-bar ordering; ties prefer latest trough then earliest base.
    Uses the exact closed suffix supplied by the worker.
    """
    result = {}
    for n in WINDOWS:
        if len(bars) < n or len(rsi6) != len(bars):
            result[str(n)] = None
            continue
        seg = bars[-n:]
        if any(b['timestamp']-a['timestamp'] != STEP for a,b in zip(seg,seg[1:])):
            result[str(n)] = None
            continue
        hi = 0
        best = None
        for i in range(1,n):
            drop = 100*(1-seg[i]['low']/seg[hi]['high'])
            if best is None or drop >= best[0]:
                best = (drop,hi,i)
            if seg[i]['high'] > seg[hi]['high']:
                hi = i
        drop,a,b = best
        base,trough,last = seg[a],seg[b],seg[-1]
        values = [v for v in rsi6[-n+a:] if v is not None and math.isfinite(v)]
        result[str(n)] = dict(peak_pct=max(0.,drop),current_pct=100*(1-last['close']/base['high']),
                              pullback_pct=100*(last['close']/trough['low']-1),
                              peak_age_min=(last['timestamp']-trough['timestamp'])//STEP,
                              base_price=base['high'],peak_price=trough['low'],
                              base_close_ms=base['timestamp']+STEP,peak_close_ms=trough['timestamp']+STEP,
                              min_rsi6=min(values) if values else None)
    return result


def directional_rows(snapshot, others, tfs, window, threshold, period=6, direction='PUMP',
                     extreme=None, max_age=0, max_correction=0, p02=None):
    """p02 is a freshness-validated, same-close aggregate or None (unknown).

    Uses V1 join/coverage rules; maps DUMP to its directional magnitude fields.
    Zero age/correction limits mean disabled. No mutation of input snapshots.
    """
    if direction not in ('PUMP','DUMP'):
        raise ValueError('invalid direction')
    if any(not math.isfinite(v) or v<0 for v in (max_age,max_correction)) or (extreme is not None and not 0<=extreme<=100):
        raise ValueError('invalid filters')
    if direction=='DUMP' and snapshot:
        mapped=[]
        for r in snapshot['rows']:
            mapped.append(dict(r,pump_watch_v1={k:dict(v,max_rsi6=None) if v is not None else None for k,v in (r.get('dump_watch_v11') or {}).items()}))
        snap=dict(snapshot,rows=mapped)
    else:
        snap=snapshot
    rows,eligible=watch_rows(snap,others,tfs,window,threshold,period)
    # P02 recent is not an active/confirmed structure. Missing coverage is unknown.
    ages={}
    available=bool(direction=='PUMP' and snapshot and p02 and not p02.get('bootstrap') and
                   p02.get('source_id')==snapshot['source_id'] and p02.get('close_ms')==snapshot['close_ms'])
    if available:
        for e in p02.get('events',[]):
            age=e.get('age_bars')
            if isinstance(age,int) and 0<=age<12:
                s=e['symbol']; ages[s]=min(age,ages.get(s,age))
    result=[]
    for r in rows:
        if max_age and r['peak_age_min']>max_age: continue
        if max_correction and r['pullback_pct']>max_correction: continue
        value=r.get('max_rsi6') if direction=='PUMP' else r.get('min_rsi6')
        reached=value is not None and (value>=(extreme if extreme is not None else 95) if direction=='PUMP' else value<=(extreme if extreme is not None else 5))
        if extreme is not None and not reached: continue
        status='RSI6 extremo' if reached else ('RSI6 desconocido' if value is None else 'Sin extremo RSI6')
        age=ages.get(r['symbol'])
        p02_status=(f'{age}m' if age is not None else ('—' if not available or p02.get('eligible')!=p02.get('expected') else 'No')) if direction=='PUMP' else None
        result.append(dict(r,extreme_rsi6=value,watch_status=status,p02_recent=p02_status))
    return result,eligible

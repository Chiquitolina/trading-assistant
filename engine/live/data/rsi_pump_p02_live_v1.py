"""P02 shadow profile on the RSI worker's exact closed 1m suffix. No orders."""
import math
import numpy as np
from engine.live.data.rsi_pump_divergence_v2 import scan, Rules, STEP, valid_ohlcv

PROFILE='P02'
KEY='rsi-market:pump-p02:v1:live:1m'
RECENT=12
MIN_BARS=400
FILTER=dict(pump_min=10.,rsi_min=95.,delta_min=5.,height_min=.5,gap_min=2,gap_max=20)

def matches(e):
    return (e['stage']=='FORMATION' and e['tf']==1 and e['pump_pct']>=10 and e['h1_rsi']>=95 and e['delta_rsi']>=5 and e['extension_pct']>=.5 and 2<=e['gap_bars']<=20)

def scan_profile(symbol,bars,rsis,target):
    """Filter the baseline V2 stream AFTER its state machine, as in V22.
    Select first eligible FORMATION per H1 before restricting recent closes.
    All evidence ends at formation, even for an older row in a current snapshot.
    The rolling 400-bar seed is not a full historical Wilder/state replay.
    """
    if len(bars)<MIN_BARS or len(bars)!=len(rsis): return dict(status='INSUFFICIENT_HISTORY',events=[])
    ends=np.array([b['timestamp']+STEP for b in bars],dtype=np.int64)
    if ends[-1]!=target or np.any(np.diff(ends)!=STEP): return dict(status='GAP',events=[])
    # Baseline V2 requires actual quote volumes; never invent missing volume.
    if any(b.get('quote_volume') is None for b in bars): return dict(status='MISSING_QUOTE_VOLUME',events=[])
    # A recent qualifying formation must have H1 within max_gap bars of it.
    if not any(r is not None and math.isfinite(r) and r>=95 for r in rsis[-(RECENT+20):]):
        return dict(status='OK',events=[])
    a=np.array([[b['open'],b['high'],b['low'],b['close'],b['volume'],b['quote_volume'],r if r is not None else np.nan] for b,r in zip(bars,rsis)],dtype=float)
    if not valid_ohlcv(a).all(): return dict(status='INVALID_OHLCV',events=[])
    events=[]; seen=set()
    for e in scan(a,ends,1,Rules()):
        if not matches(e) or e['h1_ms'] in seen: continue
        seen.add(e['h1_ms'])
        if not 0<=target-e['close_ms']<RECENT*STEP: continue
        i,j=e['h2_i'],e['h1_i']; start=max(0,j-60)
        evidence=[dict(timestamp=int(ends[k]),open=float(a[k,0]),high=float(a[k,1]),low=float(a[k,2]),close=float(a[k,3]),volume=float(a[k,4]),rsi=float(a[k,6]) if np.isfinite(a[k,6]) else None) for k in range(start,i+1)]
        events.append(dict(e,symbol=symbol,profile=PROFILE,event_id=f"{symbol}:1:{e['h1_ms']}:{e['h2_ms']}:FORMATION:{e['close_ms']}",age_bars=(target-e['close_ms'])//STEP,evidence=evidence))
    return dict(status='OK',events=events)

def identity(x): return tuple(x.get(k) for k in ('run_id','source_id','early_epoch'))

def fresh(snap,health,producer,heartbeat,replay,now):
    try:
        return bool(not replay and heartbeat and producer['phase']=='READY' and producer['running'] and health['phase']=='RUNNING' and health['symbol_early'] and all(identity(health)) and identity(snap)==identity(health) and producer['service_id']==health['source_id'] and 0<=now-health['updated_ms']<=15000 and snap['profile']==PROFILE and snap['close_ms']==now//STEP*STEP and snap['close_ms']<=snap['updated_ms']<=now)
    except (KeyError,TypeError): return False

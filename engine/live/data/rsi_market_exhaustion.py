"""V3 structural RSI exhaustion candidates. Closed contiguous bars only.
No trade signals, no future outcome labels. Fixed geometry; thresholds are UI filters.
"""
from engine.live.data.rsi_market_core import PERIODS, TF_MS, wilder

PREFIX = 'rsi-market:v3:exhaustion'
RADIUS = 2
MIN_SEP = 5
MAX_SPAN = 30
RECENT = 24
MIN_PRICE_PCT = .10
MIN_RSI_DIFF = 3.0
PLATEAU_TOL = 2.5


def exhaustion_key(tf):
    return f'{PREFIX}:{tf}'


def minimum_bars(period):
    # Full scan window plus warmup before its earliest possible anchor.
    return 5*period + MAX_SPAN + RECENT + 2*RADIUS + 1


def _pivot(bars, rsi, i, upper, step):
    v = rsi[i]
    neighbors = rsi[i-RADIUS:i] + rsi[i+1:i+RADIUS+1]
    if v is None or any(x is None for x in neighbors):
        return None
    if not all(v > x if upper else v < x for x in neighbors):
        return None
    field = 'high' if upper else 'low'
    indices = range(i-RADIUS, i+RADIUS+1)
    # Deterministic earliest price extreme in the RSI pivot confirmation window.
    j = (max if upper else min)(indices, key=lambda j: bars[j][field])
    return dict(i=i, rsi=float(v), rsi_close_ms=bars[i]['timestamp']+step,
                price=float(bars[j][field]), price_i=j,
                price_close_ms=bars[j]['timestamp']+step)


def _progress(a, b, upper):
    pct = 100*(b['price']/a['price']-1)
    return pct if upper else -pct


def _event(symbol, tf, period, kind, anchors, bars):
    step=TF_MS[tf]
    end=anchors[-1]['i']+RADIUS
    confirmed=bars[end]['timestamp']+step
    points=[{k:v for k,v in a.items() if k not in ('i','price_i')} for a in anchors]
    return dict(event_id=f'{symbol}:{tf}:{period}:{kind}:'+':'.join(str(a['rsi_close_ms']) for a in points),
                symbol=symbol,tf=tf,period=period,kind=kind,anchors=points,
                confirmed_ms=confirmed,age_bars=len(bars)-1-end,
                price_change_pct=100*(points[-1]['price']/points[0]['price']-1),
                rsi_change=points[-1]['rsi']-points[0]['rsi'],
                rsi_range=max(a['rsi'] for a in points)-min(a['rsi'] for a in points))


def detect_series(symbol, tf, period, bars, rsi):
    """Evaluate adjacent same-side RSI pivots; 2-pivot divergence / 3-pivot plateau.
    Latest pivot needs two CLOSED right bars. Price anchor is extreme +/-2 bars,
    not assumed known before the RSI pivot confirmation. No overlapping windows.
    """
    if len(bars)!=len(rsi): raise ValueError('series length mismatch')
    if len(bars)<minimum_bars(period): return []
    step=TF_MS[tf]
    if any(b['timestamp']-a['timestamp']!=step for a,b in zip(bars,bars[1:])):
        raise ValueError('non-contiguous bars')
    events=[]
    start=max(5*period, len(bars)-RECENT-RADIUS-MAX_SPAN)
    for upper in (True,False):
        pivots=[]
        for i in range(start,len(bars)-RADIUS):
            p=_pivot(bars,rsi,i,upper,step)
            if p is None: continue
            pivots.append(p)
            age=len(bars)-1-i-RADIUS
            if age>=RECENT or len(pivots)<2: continue
            a,b=pivots[-2:]
            if MIN_SEP<=b['i']-a['i']<=MAX_SPAN and _progress(a,b,upper)>=MIN_PRICE_PCT:
                diff=(a['rsi']-b['rsi']) if upper else (b['rsi']-a['rsi'])
                if diff>=MIN_RSI_DIFF:
                    events.append(_event(symbol,tf,period,'BEARISH_DIVERGENCE' if upper else 'BULLISH_DIVERGENCE',[a,b],bars))
            if len(pivots)>=3:
                a,b,c=pivots[-3:]
                if (b['i']-a['i']>=MIN_SEP and c['i']-b['i']>=MIN_SEP and c['i']-a['i']<=MAX_SPAN
                    and _progress(a,b,upper)>=MIN_PRICE_PCT and _progress(b,c,upper)>=MIN_PRICE_PCT
                    and max(x['rsi'] for x in (a,b,c))-min(x['rsi'] for x in (a,b,c))<=PLATEAU_TOL):
                    events.append(_event(symbol,tf,period,'UPPER_PLATEAU' if upper else 'LOWER_PLATEAU',[a,b,c],bars))
    return sorted(events,key=lambda e:(e['confirmed_ms'],e['event_id']))


def scan_bars(symbol,tf,bars,with_evidence=False,*,series_by_period=None,states_by_period=None):
    prices=[b['close'] for b in bars]
    eligible=[]; events=[]; evidence={}; seeds={}
    for p in PERIODS:
        if len(bars)<minimum_bars(p): continue
        eligible.append(p)
        series=series_by_period[p] if series_by_period is not None else wilder(prices,p)
        found=detect_series(symbol,tf,p,bars,series)
        if found:
            from engine.live.data.rsi_market_registry import evidence_for
            from engine.live.data.rsi_market_geometry_v352 import classify
            for e in found:
                pre=evidence_for(e,bars,series)
                e['geometry_v352']=classify(e,pre)
                if with_evidence: evidence[e['event_id']]=pre
        events.extend(found)
        if with_evidence and found:
            from engine.live.data.rsi_market_post_rsi import wilder_states
            states=states_by_period[p] if states_by_period is not None else wilder_states(prices,p); step=TF_MS[tf]
            for e in found:
                i=(e['confirmed_ms']-bars[0]['timestamp'])//step-1
                g,l=states[i]; seeds[e['event_id']]=dict(gain=g,loss=l,close=prices[i])
    result=dict(eligible=eligible,events=events)
    if with_evidence: result['evidence']=evidence; result['seeds']=seeds
    return result


def matches(event,period,low,high,lookback,require_all=False):
    if event['period']!=period or not 0<=event['age_bars']<lookback: return False
    upper=event['kind'] in ('BEARISH_DIVERGENCE','UPPER_PLATEAU')
    vals=[a['rsi'] for a in event['anchors']]
    # Divergence requires first extreme; plateau requires all contacts extreme.
    check=vals if require_all or 'PLATEAU' in event['kind'] else vals[:1]
    return all(v>=high if upper else v<=low for v in check)


def build_snapshot(tf,target,source_id,expected,scans,generated_ms):
    return dict(version=3,tf=tf,close_ms=target,source_id=source_id,generated_ms=generated_ms,
                expected=expected,scanned=len(scans),
                eligible={str(p):sum(p in s['eligible'] for s in scans.values()) for p in PERIODS},
                events=sorted((e for s in scans.values() for e in s['events']),key=lambda e:(-e['confirmed_ms'],e['event_id'])))

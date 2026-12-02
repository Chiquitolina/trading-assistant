"""V3.5.2-G1: causal geometry of V3 candidates, not a trained score.
All measurements use the original archived PRE interval, never POST.
No mutation of event identities, anchors, Wilder states or legacy acceptance.
"""
from math import isfinite
from statistics import mean
from engine.live.data.rsi_market_core import TF_MS

VERSION = '3.5.2-G1'
UPPER = ('BEARISH_DIVERGENCE', 'UPPER_PLATEAU')
KINDS = UPPER + ('BULLISH_DIVERGENCE', 'LOWER_PLATEAU')
# Frozen research defaults, NOT optimized against PnL.
MIN_EXTENSION_TR = .50
MIN_REBOUND_TR = 1.0
MIN_FIRST_IMPULSE_TR = 1.0
MIN_RSI_REBOUND = 8.0
MIN_PROMINENCE = 3.0
MAX_OFFSET = 1
MAX_CONFIRM_TR = 1.0
MAX_CONFIRM_FRACTION = .75
LABELS = {
    'TWO_IMPULSES': 'Impulsos diferenciados',
    'SWEEP_RECLAIM': 'Barrido y recuperación PRE',
    'MARGINAL_RETEST': 'Retesteo marginal',
    'WEAK_SEPARATION': 'Separación débil',
    'ANCHOR_ISSUE': 'Anclajes / extremos dudosos',
    'UNKNOWN': 'No evaluable',
}
PROFILES = {
    'ALL': 'Todos (V3, priorizados)',
    'STRUCTURAL': 'Solo impulsos diferenciados',
    'SWEEP': 'Solo barrido y recuperación',
    'EARLY': 'Impulsos diferenciados sin recuperación PRE amplia',
    'WEAK': 'Retesteos, separación débil y anclajes dudosos',
    'UNKNOWN': 'No evaluables / versión anterior',
}


def unknown(reason):
    return dict(version=VERSION, family='UNKNOWN', flags=[reason], summary={}, segments=[], contacts=[])


def classify(event, evidence):
    """Exact evidence required. Signed directional computations are mirror symmetric.
    TR14 = simple mean of 14 true ranges ending strictly before first anchor.
    A close-only retest is not equated with a wick-only sweep.
    """
    try:
        return _classify(event, evidence)
    except (KeyError, ValueError, TypeError, IndexError, OverflowError, ZeroDivisionError):
        return unknown('INVALID_OR_INCOMPLETE_PRE')


def _classify(event, evidence):
    step = TF_MS[event['tf']]; end = event['confirmed_ms']; kind = event['kind']
    if kind not in KINDS: raise ValueError('kind')
    upper = kind in UPPER; sign = 1 if upper else -1
    field = 'high' if upper else 'low'
    anchors = event['anchors']
    if len(anchors) != (3 if 'PLATEAU' in kind else 2): raise ValueError('anchors')
    first = min(min(a['price_close_ms'],a['rsi_close_ms']) for a in anchors)
    # Canonical interval is identical to V3.1 evidence_for, including warmup.
    bars = [b for b in evidence if first-20*step <= b['timestamp']+step <= end]
    times = [b['timestamp']+step for b in bars]
    if not times or times[-1]!=end or any(b-a!=step for a,b in zip(times,times[1:])): raise ValueError('gap')
    idx = {t:i for i,t in enumerate(times)}
    if any(not all(isfinite(b[k]) for k in ('open','high','low','close')) or min(b[k] for k in ('open','high','low','close'))<=0 or b['high']<max(b['open'],b['close']) or b['low']>min(b['open'],b['close']) for b in bars): raise ValueError('ohlc')
    # No fallback to a shorter TR window, to keep historical and live comparable.
    start = idx[first]
    if start < 15: return unknown('TR14_WARMUP_MISSING')
    tr = mean(max(bars[i]['high']-bars[i]['low'],abs(bars[i]['high']-bars[i-1]['close']),abs(bars[i]['low']-bars[i-1]['close'])) for i in range(start-14,start))
    if tr<=0 or not isfinite(tr): return unknown('TR14_ZERO')
    r = [b.get('rsi') for b in bars]
    # Only the relevant RSI interval must be finite. Warmup RSI may be absent.
    if any(v is None or not isfinite(v) or not 0<=v<=100 for v in r[start-2:]): raise ValueError('rsi')
    p = [sign*b[field] for b in bars]; c = [sign*b['close'] for b in bars]
    rr = [None if v is None else sign*v for v in r]
    contacts=[]; ri=[]; pi=[]
    for a in anchors:
        i,j=idx[a['rsi_close_ms']],idx[a['price_close_ms']]
        if i<2 or i+2>=len(bars) or abs(j-i)>2: raise ValueError('unconfirmed anchor')
        if abs(r[i]-a['rsi'])>1e-9 or bars[j][field]!=a['price']: raise ValueError('anchor mismatch')
        if not all(rr[i]>rr[k] for k in (i-2,i-1,i+1,i+2)): raise ValueError('nonpivot')
        if p[j]!=max(p[i-2:i+3]): raise ValueError('price window')
        prom=min(rr[i]-min(rr[i-2:i]),rr[i]-min(rr[i+1:i+3]))
        # Independent price extremum needs one known candle on each side.
        local=None if j==0 or j==len(bars)-1 else p[j]>p[j-1] and p[j]>p[j+1]
        ri.append(i); pi.append(j)
        contacts.append(dict(rsi_close_ms=times[i],price_close_ms=times[j],offset_bars=j-i,
                             rsi_prominence=prom,price_pivot_radius1=local,
                             price_wick_tr=(p[j]-c[j])/tr))
    if end!=times[ri[-1]+2] or any(b<=a for a,b in zip(ri,ri[1:])): raise ValueError('confirmation')
    flags=[]; segments=[]
    def flag(name):
        if name not in flags: flags.append(name)
    if max(abs(i-j) for i,j in zip(ri,pi))>MAX_OFFSET: flag('OFFSET_GT_1')
    if any(x['price_pivot_radius1'] is False for x in contacts): flag('PRICE_PIVOT_NOT_STRICT')
    if any(x['price_pivot_radius1'] is None for x in contacts): flag('PRICE_PIVOT_UNCONFIRMED')
    if min(x['rsi_prominence'] for x in contacts)<MIN_PROMINENCE: flag('LOW_RSI_PROMINENCE')
    if any(b<=a+1 for a,b in zip(pi,pi[1:])): return dict(version=VERSION,family='ANCHOR_ISSUE',flags=flags+['PRICE_ANCHORS_NOT_SEPARATED'],summary={},segments=[],contacts=contacts)
    first_price=pi[0]
    # Ten PRE closes before the first price contact, latest tie for deterministic speed.
    first_turn=min(range(first_price-10,first_price),key=lambda i:(c[i],-i))
    first_impulse=(c[first_price]-c[first_turn])/tr
    if first_impulse<MIN_FIRST_IMPULSE_TR: flag('WEAK_FIRST_IMPULSE')
    for k,(a,b) in enumerate(zip(pi,pi[1:])):
        ia,ib=ri[k:k+2]
        extension=(p[b]-p[a])/tr
        close_extension=(c[b]-c[a])/tr
        # A real counter-move is measured using CLOSES relative to both wick extremes.
        # Also measure close-to-close separation, so giant wicks alone cannot qualify.
        turn=min(range(a+1,b),key=lambda i:(c[i],-i))
        middle=c[turn]
        rebound=(min(p[a],p[b])-middle)/tr
        close_rebound=(min(c[a],c[b])-middle)/tr
        rsi_rebound=min(rr[ia],rr[ib])-min(rr[ia+1:ib])
        # Distinguish whether a more adverse price extreme was skipped between anchors.
        intervening=max(p[a+1:b])>max(p[a],p[b])
        # Require the intermediate close to genuinely separate the two contacts.
        separated=close_rebound>=MIN_REBOUND_TR and rsi_rebound>=MIN_RSI_REBOUND
        if extension<MIN_EXTENSION_TR: flag('MARGINAL_EXTENSION')
        if not separated: flag('WEAK_INTERMEDIATE_REBOUND')
        if close_extension<=0: flag('WICK_ONLY_EXTENSION')
        if intervening: flag('INTERVENING_PRICE_EXTREME')
        # Reclaim must be an observed close strictly inside the previous level,
        # following a new wick extreme. This does not infer order within a candle.
        sweep=p[b]>p[a] and c[b]<=c[a] and any(v<p[a] for v in c[b:])
        segments.append(dict(from_contact=k+1,to_contact=k+2,extension_tr=extension,
            close_extension_tr=close_extension,rebound_tr=rebound,close_rebound_tr=close_rebound,
            rsi_rebound=rsi_rebound,second_impulse_tr=(c[b]-middle)/tr,second_impulse_tr_per_bar=(c[b]-middle)/(tr*(b-turn)),price_separation_bars=b-a,rsi_separation_bars=ib-ia,
            intervening_price_extreme=intervening,separated=separated,sweep_reclaim=sweep))
    last=pi[-1]; recovery=(p[last]-c[-1])/tr
    fraction=recovery/segments[-1]['rebound_tr'] if segments[-1]['rebound_tr']>0 else None
    if recovery>MAX_CONFIRM_TR or (fraction is not None and fraction>MAX_CONFIRM_FRACTION): flag('LARGE_PRE_CONFIRM_RECOVERY')
    if max(p[last:])>p[last]: flag('POST_ANCHOR_NEW_EXTREME_PRE_CONFIRM')
    bad={'OFFSET_GT_1','PRICE_PIVOT_NOT_STRICT','PRICE_PIVOT_UNCONFIRMED','INTERVENING_PRICE_EXTREME','POST_ANCHOR_NEW_EXTREME_PRE_CONFIRM'}
    if bad.intersection(flags): family='ANCHOR_ISSUE'
    elif {'WEAK_INTERMEDIATE_REBOUND','LOW_RSI_PROMINENCE','WEAK_FIRST_IMPULSE'}.intersection(flags): family='WEAK_SEPARATION'
    elif all(s['extension_tr']>=MIN_EXTENSION_TR and s['close_extension_tr']>0 for s in segments): family='TWO_IMPULSES'
    elif segments[-1]['sweep_reclaim']: family='SWEEP_RECLAIM'
    else: family='MARGINAL_RETEST'
    return dict(version=VERSION,family=family,flags=flags,contacts=contacts,segments=segments,summary=dict(
        tr14=tr,first_impulse_tr=first_impulse,first_impulse_tr_per_bar=first_impulse/(first_price-first_turn),
        min_second_impulse_tr=min(s['second_impulse_tr'] for s in segments),min_extension_tr=min(s['extension_tr'] for s in segments),
        min_close_extension_tr=min(s['close_extension_tr'] for s in segments),
        min_close_rebound_tr=min(s['close_rebound_tr'] for s in segments),
        min_rsi_rebound=min(s['rsi_rebound'] for s in segments),
        min_rsi_prominence=min(x['rsi_prominence'] for x in contacts),
        max_abs_offset_bars=max(abs(x['offset_bars']) for x in contacts),
        confirm_recovery_tr=recovery,confirm_recovery_fraction=fraction,
        confirm_recovery_pct=100*(p[last]-c[-1])/abs(p[last]),
        confirm_delay_price_bars=len(bars)-1-last,confirm_delay_rsi_bars=len(bars)-1-ri[-1],
        rsi_at_confirmation=r[-1]))


def geometry_of(event):
    g=event.get('geometry_v352')
    return g if isinstance(g,dict) and g.get('version')==VERSION and g.get('family') in LABELS else unknown('LEGACY_UNANNOTATED')


def matches_profile(event, profile):
    g=geometry_of(event); f=g['family']
    if profile=='ALL': return True
    if profile=='STRUCTURAL': return f=='TWO_IMPULSES'
    if profile=='SWEEP': return f=='SWEEP_RECLAIM'
    if profile=='EARLY': return f=='TWO_IMPULSES' and 'LARGE_PRE_CONFIRM_RECOVERY' not in g['flags']
    if profile=='WEAK': return f in ('MARGINAL_RETEST','WEAK_SEPARATION','ANCHOR_ISSUE')
    if profile=='UNKNOWN': return f=='UNKNOWN'
    raise ValueError('unknown profile')


def priority(event):
    g=geometry_of(event)
    # Ranking by categorical geometry only, not an estimated win probability.
    return (list(LABELS).index(g['family']), 'LARGE_PRE_CONFIRM_RECOVERY' in g['flags'], -event['confirmed_ms'],event['event_id'])


def flat_metrics(g):
    return dict(geometry_version=g['version'],geometry_family=g['family'],geometry_flags='|'.join(g['flags']),**g['summary'])

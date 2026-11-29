"""V3.3 read-only PRE diagnostics. No detector changes, no outcome access."""
from math import isfinite
from statistics import mean
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_exhaustion import RADIUS

UPPER = ('BEARISH_DIVERGENCE', 'UPPER_PLATEAU')
KINDS = (*UPPER, 'BULLISH_DIVERGENCE', 'LOWER_PLATEAU')


def pre_series(event, bars):
    """Reject gaps/duplicates; explicitly exclude all bars after confirmation."""
    step = TF_MS[event['tf']]; end = event['confirmed_ms']
    pre = [b for b in bars if b['timestamp'] + step <= end]
    times = [b['timestamp']+step for b in pre]
    if not times or times[-1] != end or any(b-a != step for a,b in zip(times,times[1:])):
        raise ValueError('Evidencia PRE incompleta o no consecutiva')
    if event['kind'] not in KINDS: raise ValueError('Mecanismo desconocido')
    return pre, times


def rsi_pivots(event, bars):
    """All strict RSI pivots in available PRE, confirmed by the event cutoff."""
    pre, times = pre_series(event,bars)
    out=[]
    for i in range(RADIUS,len(pre)-RADIUS):
        v=pre[i].get('rsi')
        ns=[b.get('rsi') for b in pre[i-RADIUS:i]+pre[i+1:i+RADIUS+1]]
        if v is None or not isfinite(v) or any(x is None or not isfinite(x) for x in ns): continue
        for upper in (True,False):
            if all(v>x if upper else v<x for x in ns):
                out.append(dict(close_ms=times[i],confirmed_ms=times[i+RADIUS],rsi=v,side='HIGH' if upper else 'LOW',
                    prominence=min(v-min(ns[:RADIUS]),v-min(ns[RADIUS:])) if upper else min(max(ns[:RADIUS])-v,max(ns[RADIUS:])-v)))
    return out


def relation(a,b,upper):
    if b==a: return 'EH' if upper else 'EL'
    return ('HH' if b>a else 'LH') if upper else ('HL' if b>a else 'LL')


def quality(event,bars,low=15,high=85):
    if not 0<=low<high<=100: raise ValueError('Umbrales inválidos')
    pre,times=pre_series(event,bars); step=TF_MS[event['tf']]
    by_time=dict(zip(times,pre)); anchors=event['anchors']; upper=event['kind'] in UPPER
    if len(anchors)!=(3 if 'PLATEAU' in event['kind'] else 2): raise ValueError('Cantidad de anclajes inválida')
    field='high' if upper else 'low'
    pts=[]; segments=[]; piv={p['close_ms']:p for p in rsi_pivots(event,pre)}
    for i,a in enumerate(anchors):
        rt,pt=a['rsi_close_ms'],a['price_close_ms']
        if rt not in by_time or pt not in by_time or rt+RADIUS*step>event['confirmed_ms']: raise ValueError('Anclaje fuera del PRE confirmado')
        actual=by_time[rt].get('rsi'); prev=anchors[i-1] if i else None
        local=piv.get(rt)
        pts.append(dict(contact=i+1,rsi_ms=rt,price_ms=pt,rsi=a['rsi'],price=a['price'],
            price_label=relation(prev['price'],a['price'],upper) if prev else ('H1' if upper else 'L1'),
            rsi_label=relation(prev['rsi'],a['rsi'],upper) if prev else ('H1' if upper else 'L1'),
            offset_bars=(pt-rt)//step, rsi_error=None if actual is None else actual-a['rsi'],
            price_match=by_time[pt][field]==a['price'],
            prominence=local['prominence'] if local and local['side']==('HIGH' if upper else 'LOW') else None,
            confirmed_ms=rt+RADIUS*step))
        if prev:
            distance=(rt-prev['rsi_close_ms'])//step
            if distance<=0: raise ValueError('Anclajes RSI desordenados')
            inside=[b.get('rsi') for b,t in zip(pre,times) if prev['rsi_close_ms']<t<rt]
            depth=None
            if inside and all(v is not None and isfinite(v) for v in inside):
                depth=max(0,min(prev['rsi'],a['rsi'])-min(inside)) if upper else max(0,max(inside)-max(prev['rsi'],a['rsi']))
            segments.append(dict(segment=f'{i}–{i+1}',separation_bars=distance,
                price_change_pct=100*(a['price']/prev['price']-1),rsi_change=a['rsi']-prev['rsi'],retracement_rsi=depth))
    first,last=anchors[0],anchors[-1]; span=(last['rsi_close_ms']-first['rsi_close_ms'])//step
    window=[b for b,t in zip(pre,times) if first['rsi_close_ms']<=t<=event['confirmed_ms']]
    known=[b['rsi'] for b in window if b.get('rsi') is not None and isfinite(b['rsi'])]
    extreme=[(b.get('rsi') is not None and (b['rsi']>=high if upper else b['rsi']<=low)) for b in window]
    run=longest=0
    for flag in extreme:
        run=run+1 if flag else 0; longest=max(longest,run)
    tr=[max(b['high']-b['low'],abs(b['high']-a['close']),abs(b['low']-a['close'])) for a,b in zip(pre,pre[1:])]
    atr=mean(tr[-14:]) if len(tr)>=14 else None
    vals=[a['rsi'] for a in anchors]; pct=100*(last['price']/first['price']-1)
    summary=dict(span_bars=span,price_change_pct=pct,price_pct_per_rsi_bar=pct/span,
        rsi_points_per_bar=(last['rsi']-first['rsi'])/span,rsi_range=max(vals)-min(vals),
        min_prominence=min((p['prominence'] for p in pts),default=None) if all(p['prominence'] is not None for p in pts) else None,
        extreme_bars=sum(extreme),longest_extreme_run=longest,extreme_known_bars=len(known),extreme_window_bars=len(window),
        mean_tr14_pct=100*atr/pre[-1]['close'] if atr is not None else None,
        price_move_in_tr14=abs(last['price']-first['price'])/atr if atr else None,
        anchor_rsi_max_error=max(abs(p['rsi_error']) for p in pts) if all(p['rsi_error'] is not None for p in pts) else None,
        all_price_anchors_match=all(p['price_match'] for p in pts),
        max_abs_offset_bars=max(abs(p['offset_bars']) for p in pts))
    return dict(summary=summary,contacts=pts,segments=segments)

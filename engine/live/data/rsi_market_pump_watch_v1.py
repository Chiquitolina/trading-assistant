"""Closed 1m chronological pump watchlist; not a P02 signal detector."""
import math

WINDOWS = (15, 30, 60, 120)
STEP = 60_000


def pump_windows(bars, rsi6):
    """Called with the worker's validated, contiguous, exact-target suffix.

    Strictly earlier low -> later high; never infer intrabar order. Each
    window must be fully covered. Peak is the strongest ordered rise within
    the window, not max(high)/min(low) regardless of order. Ties keep the
    latest peak, then earliest low. Current return is from the selected base.
    """
    result = {}
    for n in WINDOWS:
        if len(bars) < n or len(rsi6) != len(bars):
            result[str(n)] = None
            continue
        segment = bars[-n:]
        if any(b['timestamp'] - a['timestamp'] != STEP for a, b in zip(segment, segment[1:])):
            result[str(n)] = None
            continue
        low_i = 0
        best = None
        for i in range(1, n):
            rise = 100 * (segment[i]['high'] / segment[low_i]['low'] - 1)
            if best is None or rise >= best[0]:
                best = (rise, low_i, i)
            if segment[i]['low'] < segment[low_i]['low']:
                low_i = i
        rise, a, b = best
        base, peak, last = segment[a], segment[b], segment[-1]
        # RSI extreme since the chosen base, including subsequent closed bars.
        values = [v for v in rsi6[-n+a:] if v is not None and math.isfinite(v)]
        result[str(n)] = dict(peak_pct=max(0., rise), current_pct=100*(last['close']/base['low']-1),
                             pullback_pct=100*(1-last['close']/peak['high']),
                             peak_age_min=(last['timestamp']-peak['timestamp'])//STEP,
                             base_price=base['low'], peak_price=peak['high'],
                             base_close_ms=base['timestamp']+STEP, peak_close_ms=peak['timestamp']+STEP,
                             max_rsi6=max(values) if values else None)
    return result


def watch_rows(snapshot, others, tfs, window, threshold, period=6, min_rsi6=None):
    """Join already freshness-validated snapshots, never use a future TF close.

    Unknown window coverage is counted, never treated as zero movement.
    Optional RSI filter uses maximum RSI6 since the selected base, not current RSI.
    """
    if window not in WINDOWS or period not in (6,9,14,21) or not math.isfinite(threshold) or threshold < 0:
        raise ValueError('invalid watch configuration')
    if not snapshot:
        return [], 0
    source, close = snapshot['source_id'], snapshot['close_ms']
    indexes = {}
    for tf in tfs:
        s = snapshot if tf == '1m' else others.get(tf)
        indexes[tf] = {r['symbol']:r.get(f'rsi_{period}') for r in s['rows']} if s and s.get('source_id') == source and s.get('tf') == tf and s.get('close_ms',close+1) <= close else {}
    rows, eligible = [], 0
    for r in snapshot['rows']:
        pump = (r.get('pump_watch_v1') or {}).get(str(window))
        if pump is None:
            continue
        eligible += 1
        if pump['peak_pct'] < threshold or (min_rsi6 is not None and (pump['max_rsi6'] is None or pump['max_rsi6'] < min_rsi6)):
            continue
        sym = r['symbol']
        rows.append(dict(symbol=sym, **pump, price=r['price'], **{f'RSI {tf}':indexes[tf].get(sym) for tf in tfs}))
    rows.sort(key=lambda r: (-r['peak_pct'], r['peak_age_min'], r['symbol']))
    return rows, eligible

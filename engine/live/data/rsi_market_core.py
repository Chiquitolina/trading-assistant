"""Pure closed-candle RSI Market Lab V1 calculations (no network)."""
import json
import math
from statistics import mean, median, pstdev

PERIODS = (6, 9, 14, 21)
TF_MS = dict(zip(('1m','5m','15m','30m','1h','4h','1d'),
                 (60000,300000,900000,1800000,3600000,14400000,86400000)))
PREFIX = 'rsi-market:v1'


def snapshot_key(tf):
    return f'{PREFIX}:snapshot:{tf}'


def boundary(now_ms, tf, settle_ms=8000):
    step = TF_MS[tf]
    return ((now_ms-settle_ms)//step)*step


def wilder(values, period):
    """SMA seed of the first period differences, then Wilder smoothing.
    Flat series convention: RSI 50; zero loss with positive gains: 100.
    """
    out = [None]*len(values)
    if len(values) <= period:
        return out
    changes = [b-a for a,b in zip(values,values[1:])]
    gain = mean(max(0,d) for d in changes[:period])
    loss = mean(max(0,-d) for d in changes[:period])
    for i in range(period,len(values)):
        if i > period:
            d = changes[i-1]
            gain = (gain*(period-1)+max(0,d))/period
            loss = (loss*(period-1)+max(0,-d))/period
        out[i] = 50.0 if gain == loss == 0 else (100.0 if loss == 0 else 100-100/(1+gain/loss))
    return out


def closed_suffix(raw, symbol, tf, close_ms):
    """Exact-target, contiguous valid suffix; never forward fill or use future bars."""
    step = TF_MS[tf]
    if close_ms % step:
        raise ValueError('unaligned close boundary')
    valid, conflicts = {}, set()
    for item in raw:
        try:
            c = json.loads(item) if isinstance(item,(str,bytes)) else item
            if c.get('symbol') != symbol or str(c.get('timeframe')).lower() != tf or c.get('type') != 'closed_candle':
                continue
            ts = int(c['timestamp'])
            if ts % step or ts+step > close_ms:
                continue
            if 'close_timestamp' in c and int(c['close_timestamp']) not in (ts+step-1, ts+step):
                continue
            o,h,l,p,v = (float(c[k]) for k in ('open','high','low','close','volume'))
            if not all(math.isfinite(x) for x in (o,h,l,p,v)) or min(o,h,l,p)<=0 or v<0 or h<max(o,p) or l>min(o,p) or h<l:
                continue
            q = c.get('quoteVolume',c.get('quote_volume'))
            q = float(q) if q is not None else None
            if q is not None and (not math.isfinite(q) or q<0): q = None
            bar = dict(timestamp=ts,open=o,high=h,low=l,close=p,volume=v,quote_volume=q)
            if ts in valid and valid[ts] != bar: conflicts.add(ts)
            valid[ts]=bar
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            continue
    result=[]
    ts=close_ms-step
    while ts in valid and ts not in conflicts:
        result.append(valid[ts]); ts-=step
    return result[::-1]


def summarize(symbol, tf, bars, *, series_by_period=None):
    if not bars: return None
    prices=[b['close'] for b in bars]
    last=bars[-1]
    row={'symbol':symbol,'price':prices[-1],'bars':len(bars),
         'quote_volume':last['quote_volume']}
    for p in PERIODS:
        series=series_by_period[p] if series_by_period is not None else wilder(prices,p)
        row[f'rsi_{p}']=series[-1]
        row[f'delta_{p}']=series[-1]-series[-2] if len(series)>1 and series[-1] is not None and series[-2] is not None else None
    for label,ms in [('1h',3600000),('4h',14400000),('24h',86400000)]:
        n=ms//TF_MS[tf]
        row[f'return_{label}']=100*(prices[-1]/prices[-n-1]-1) if n and ms%TF_MS[tf]==0 and len(prices)>n else None
    n=86400000//TF_MS[tf]
    q=[b['quote_volume'] for b in bars[-n:]]
    row['volume_24h']=sum(q) if len(q)==n and all(x is not None for x in q) else None
    previous=[b['volume'] for b in bars[-21:-1]]
    row['relative_volume']=last['volume']/mean(previous) if len(previous)==20 and mean(previous)>0 else None
    tr=[max(b['high']-b['low'],abs(b['high']-a['close']),abs(b['low']-a['close'])) for a,b in zip(bars,bars[1:])]
    atr=None
    if len(tr)>=14:
        atr=mean(tr[:14])
        for t in tr[14:]: atr=(13*atr+t)/14
    row['atr_pct']=100*atr/prices[-1] if atr is not None else None
    return row


def metrics(rows, period, low=30, high=70):
    vals=[r[f'rsi_{period}'] for r in rows if r.get(f'rsi_{period}') is not None]
    ds=[r[f'delta_{period}'] for r in rows if r.get(f'delta_{period}') is not None]
    n=len(vals)
    return dict(valid=n, mean=mean(vals) if n else None, median=median(vals) if n else None,
                dispersion=pstdev(vals) if n else None,
                above50=100*sum(v>50 for v in vals)/n if n else None,
                overbought=sum(v>=high for v in vals),oversold=sum(v<=low for v in vals),
                rising=100*sum(v>0 for v in ds)/len(ds) if ds else None)

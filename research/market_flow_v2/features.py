"""Closed 5-minute bars, labelled by exclusive end. No outcomes in this module."""
import numpy as np
import pandas as pd

STEP = pd.Timedelta(minutes=5)


def _relative(q, n):
    # Same UTC phase every n bars: 42 complete, non-overlapping prior windows.
    a = q.to_numpy()
    mat = np.pad(a, (0, (-len(a)) % n), constant_values=np.nan).reshape(-1, n)
    baseline = pd.DataFrame(mat).rolling(42).median().shift().to_numpy().ravel()[:len(a)]
    return q / np.where(baseline > 0, baseline, np.nan)


def _local(x):
    x = x.copy()
    q = x.quote
    for n, tag in [(1,'5m'), (3,'15m'), (12,'1h'), (48,'4h')]:
        amount = q.rolling(n).sum()
        x['quote_'+tag] = amount
        x['ret_'+tag] = 100 * (x.close / x.close.shift(n) - 1)
        x['rvol_'+tag] = _relative(amount, n)
        if 'baseline_'+tag in x:
            ref=x['baseline_'+tag]
            x['rvol_'+tag]=x['rvol_'+tag].fillna(amount/ref.where(ref>0))
        x['acc_'+tag] = amount / amount.shift(n).replace(0,np.nan)
    x['acceleration'] = x.acc_15m
    x['trades_1h'] = x.trades.rolling(12).sum()
    x['cvd_1h'] = (2*x.buy - q).rolling(12).sum()
    x['delta_pct'] = 100*(2*x.buy.rolling(3).sum()/x.quote_15m.replace(0,np.nan)-1)
    x['oi_change'] = 100*(x.oi / x.oi.shift(12).replace(0,np.nan)-1)
    x['efficiency'] = x.ret_15m.abs() / x.rvol_15m.replace(0,np.nan)
    return x


def _pct(x, key):
    g = x.groupby(key, sort=False)
    return (g.rank()-1)*100/(g.transform('count')-1).replace(0,np.nan)


def build(bars, min_symbols=2):
    x = bars.copy()
    x['ts'] = pd.to_datetime(x.ts, utc=True)
    if x.empty or x[['ts','symbol']].isna().any().any() or x.duplicated(['symbol','ts']).any():
        raise ValueError('Faltan datos o hay duplicados símbolo/fecha')
    if not x.ts.eq(x.ts.dt.floor('5min')).all():
        raise ValueError('Se esperan cierres UTC de 5m')
    for col in ['trades','buy','oi']:
        if col not in x:
            x[col] = np.nan
    if (not np.isfinite(x[['open','high','low','close','quote']]).all().all()
        or (x.low<=0).any() or (x.high<x[['open','close']].max(axis=1)).any()
        or (x.low>x[['open','close']].min(axis=1)).any() or (x.quote<0).any()
        or (x.buy<0).any() or (x.buy>x.quote+1e-6).any()):
        raise ValueError('OHLC o volumen inválido')
    x = x.sort_values(['symbol','ts']).reset_index(drop=True)
    x['symbol'] = x.symbol.astype('category')
    seg = (x.symbol.ne(x.symbol.shift()) | x.ts.diff().ne(STEP)).cumsum()
    x = pd.concat([_local(g) for _,g in x.groupby(seg,sort=False) if len(g)],copy=False)
    t = x.ts
    valid = x.ret_4h.notna() & (x.quote_1h>0)
    x['coverage_n'] = valid.groupby(t).transform('sum')
    valid &= x.coverage_n.ge(min_symbols)
    for tag in ['15m','1h','4h']:
        ret = x['ret_'+tag].where(valid)
        x['rank_'+tag] = ret.groupby(t).rank(method='first',ascending=False)
        x['ret_pct_'+tag] = _pct(ret,t)
        x['vol_pct_'+tag] = _pct(x['rvol_'+tag].where(valid),t)
        x['leader_'+tag] = (x['ret_pct_'+tag]>=80) & (x['vol_pct_'+tag]>=80)
    x['btc_1h'] = x.ret_1h.where(x.symbol=='BTCUSDT').groupby(t).transform('first')
    x['breadth'] = (100*x.ret_1h.gt(0).where(valid).groupby(t).transform('mean'))
    q = x.quote_1h.where(valid)
    x['share_pct'] = 100*q/q.groupby(t).transform('sum')
    x['share_change'] = x.share_pct-x.share_pct.groupby(seg).shift(12)
    x['rank_gain'] = x.rank_1h.groupby(seg).shift(3)-x.rank_1h
    top = x.rank_1h.le(10)
    x['top_minutes'] = 5*top.groupby((~top | seg.ne(seg.shift())).cumsum()).cumsum()
    # Fixed weights. A neutral percentile for absent optional inputs.
    x['score'] = (.20*x.ret_pct_1h + .15*x.ret_pct_4h +
                  .20*x.vol_pct_1h.fillna(50) + .10*x.vol_pct_4h.fillna(50) +
                  .15*_pct(x.share_change.where(valid),t).fillna(50) +
                  .10*_pct(x.acceleration.where(valid),t).fillna(50) +
                  .10*_pct(x.delta_pct.where(valid),t).fillna(50))
    x['rank_flow'] = x.score.groupby(t).rank(method='first',ascending=False)
    hot = x.rvol_1h.ge(1.5)
    fading = (x.ret_1h>0) & (x.ret_15m<=0) & (x.acceleration<1)
    x['state'] = pd.Categorical(np.select([
        ~valid, hot & (x.ret_1h<0) & (x.delta_pct<0), hot & fading,
        x.leader_1h & x.leader_4h & (x.ret_1h>0),
        hot & (x.ret_15m>0) & (x.acceleration>1.25),
        (x.acceleration>=1.5) & (x.share_change>0) & (x.ret_15m.abs()<.5)],
        ['Unavailable','Distribution','Exhaustion','Leadership','Expansion','Emerging'],
        default='Inactive'))
    return x

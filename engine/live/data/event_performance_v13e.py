"""Read-only causal event outcome measurements from validated BTC 1m OHLCV.
A bar's close_ms is the exclusive end boundary. Entry is the first minute
open strictly after the decision plus configured latency. No pre-entry
extrema are included. Completed horizons require every minute.
"""
import pandas as pd
import numpy as np
from engine.live.data.market_intelligence_v1 import MIN, TF, aggregate, load_bars

HORIZONS=(5,15,30,60,120,180,240)


def decision_ms(event):
    available=int(event['available_ms'])
    if event.get('origin')=='RECONSTRUCTED':
        return available
    return max(available,int(event['recorded_ms']))


def measure(bars,event,asof_ms,delay_seconds=0,horizons=HORIZONS):
    if delay_seconds<0:raise ValueError('negative latency')
    if event['side'] not in ('BULLISH','BEARISH'):raise ValueError('invalid direction')
    if not horizons or any(int(h)!=h or h<=0 for h in horizons):raise ValueError('invalid horizons')
    decision=decision_ms(event)
    entry=(int(decision+delay_seconds*1000)//MIN+1)*MIN
    end=entry+max(horizons)*MIN
    # Source is already validated by load_bars. Exact minute grid; no fill.
    d=bars.loc[(bars.close_ms>entry)&(bars.close_ms<=min(end,asof_ms))].set_index('close_ms')
    grid=np.arange(entry+MIN,end+MIN,MIN,dtype=np.int64)
    d=d.reindex(grid);d.index.name='close_ms'
    sign=1 if event['side']=='BULLISH' else -1
    price=float(d.open.iloc[0]) if pd.notna(d.open.iloc[0]) else None
    rows=[]
    for h in horizons:
        x=d.iloc[:h];exit_ms=entry+h*MIN
        state='OK' if exit_ms<=asof_ms and x[['open','high','low','close']].notna().all().all() and price is not None else 'PENDING' if exit_ms>asof_ms else 'MISSING_DATA'
        row=dict(horizon_min=h,exit_ms=exit_ms,state=state,return_pct=None,mfe_pct=None,mae_pct=None)
        if state=='OK':
            best=x.high.max() if sign==1 else x.low.min();worst=x.low.min() if sign==1 else x.high.max()
            row.update(return_pct=100*sign*(float(x.close.iloc[-1])/price-1),mfe_pct=max(0.,100*sign*(best/price-1)),mae_pct=min(0.,100*sign*(worst/price-1)))
        rows.append(row)
    return dict(decision_ms=decision,entry_ms=entry,entry_price=price,rows=rows)


def formation_candles(bars,event,asof_ms):
    pts=event['points'];tf=event['tf'];step=TF[tf]*MIN
    start=min(p['close_ms'] for p in pts)-step;end=min(max(p['close_ms'] for p in pts),asof_ms)
    b=aggregate(bars.loc[(bars.close_ms>start)&(bars.close_ms<=end)],tf)
    return b.reindex([p['close_ms'] for p in pts])

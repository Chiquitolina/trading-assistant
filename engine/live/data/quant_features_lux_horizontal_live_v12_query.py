"""Read-only visualization queries and descriptive flow calculations."""
import math
import sqlite3
from pathlib import Path
from urllib.parse import quote
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_live_v12 import MIN, BIN_MS, VERSION

BUBBLE_COLS=['bucket_ms','segment','side','px_group','base','quote','n','max_agg_quote','low','high','price']


def connect_read(path):
    db=sqlite3.connect('file:'+quote(str(Path(path).resolve()),safe='/')+'?mode=ro',uri=True,timeout=3)
    db.execute('PRAGMA query_only=ON')
    row=db.execute("SELECT value FROM meta WHERE key='version'").fetchone()
    if not row or row[0]!=VERSION:db.close();raise ValueError('Incompatible flow database')
    return db


def bubbles(db,s,start,end,seconds=15,price_bps=5,min_quote=0,max_bubbles=1000,sides=('BUY','SELL')):
    if seconds not in (5,15,30,60) or price_bps not in (1,2,5,10,20) or not 1<=max_bubbles<=2000:
        raise ValueError('Invalid bubble settings')
    interval=seconds*1000
    if end<=start or end-start>7*24*60*MIN:raise ValueError('Invalid window')
    sides=tuple(dict.fromkeys(sides))
    if not set(sides)<={'BUY','SELL'}:raise ValueError('Invalid side')
    if not sides:return pd.DataFrame(columns=BUBBLE_COLS)
    placeholders=','.join('?' for _ in sides)
    # Using only full base cells at left boundary, no future timestamp past end.
    # Caller chooses end at completed 5s boundary; last cell is excluded if partial.
    lo=(start+BIN_MS-1)//BIN_MS*BIN_MS;hi=end//BIN_MS*BIN_MS
    return pd.read_sql_query(f"""
    WITH g AS (
      SELECT (bucket_ms / ?) * ? AS bucket_ms,segment,side,
        CASE WHEN price_bin>=0 THEN price_bin / ? ELSE -((-price_bin + ? - 1) / ?) END AS px_group,
        SUM(base) base,SUM(quote) quote,SUM(n) n,MAX(max_agg_quote) max_agg_quote,MIN(low) low,MAX(high) high
      FROM bubbles WHERE symbol=? AND bucket_ms>=? AND bucket_ms<? AND side IN ({placeholders})
      GROUP BY 1,2,3,4
    )
    SELECT *,quote/base price FROM g WHERE quote>=?
    ORDER BY quote DESC LIMIT ?
    """,db,params=(interval,interval,price_bps,price_bps,price_bps,s,lo,hi,*sides,min_quote,max_bubbles))


def minutes(db,s,start,end):
    # Completed one-minute cells only. No partial future data in event view.
    lo=(start+MIN-1)//MIN*MIN;hi=end//MIN*MIN
    q=pd.read_sql_query("""SELECT m.*,g.start_ms,g.end_ms,g.start_reason,g.end_reason
        FROM minute m JOIN segments g ON m.segment=g.id
        WHERE m.symbol=? AND m.minute_ms>=? AND m.minute_ms<? ORDER BY m.minute_ms,m.first_ms""",db,params=(s,lo,hi))
    if q.empty:
        for c in ('complete','delta','total','cvd'):q[c]=pd.Series(dtype=float)
        return q
    q['complete']=(q.start_ms<=q.minute_ms)&(q.end_ms>=q.minute_ms+MIN)
    q['delta']=q.buy-q.sell;q['total']=q.buy+q.sell
    # CVD is relative to first retained cell within each observed segment; gaps are never bridged.
    q['cvd']=q.groupby('segment',sort=False).delta.cumsum()
    return q


def summary(q,start,end):
    expected=max(0,(end//MIN - (start+MIN-1)//MIN))
    complete=q[q.complete.astype(bool)] if len(q) else q
    unique=int(complete.minute_ms.nunique()) if len(complete) else 0
    metrics=dict(expected_minutes=expected,complete_minutes=unique,buy=float(q.buy.sum()) if len(q) else 0.,
                  sell=float(q.sell.sum()) if len(q) else 0.,delta=float(q.delta.sum()) if len(q) else 0.,
                  messages=int(q.n.sum()) if len(q) else 0,latest=None,relative=None)
    if complete.empty:return metrics
    r=complete.iloc[-1];t=int(r.minute_ms)
    # Latest complete minute must end recently, not simply last available from hours ago.
    if end-(t+MIN)>2*MIN:return metrics
    prev=complete[(complete.segment==r.segment)&(complete.minute_ms.between(t-20*MIN,t-MIN))]
    rel=None
    if len(prev)==20 and prev.minute_ms.nunique()==20:
        median=float(prev.total.median())
        if median>0:rel=float(r.total/median)
    move=10000*(float(r.close)/float(r.open)-1)
    buy=float(r.buy);sell=float(r.sell);total=buy+sell
    metrics['latest']=dict(minute_ms=t,buy=buy,sell=sell,delta=buy-sell,delta_pct=100*(buy-sell)/total if total>0 else None,
                           move_bps=move,up_bps=10000*(float(r.high)/float(r.open)-1),
                           down_bps=10000*(float(r.low)/float(r.open)-1),
                           up_bps_per_100k=max(0.,move)/(buy/100000) if buy>0 else None,
                           down_bps_per_100k=max(0.,-move)/(sell/100000) if sell>0 else None)
    metrics['relative']=rel
    return metrics


def event_refs(db,s,limit=60):
    return pd.read_sql_query('SELECT * FROM radar_events WHERE symbol=? ORDER BY observed_ms DESC LIMIT ?',db,params=(s,limit))


def coverage_intervals(db,s,start,end):
    return pd.read_sql_query('''WITH retained AS (SELECT segment,MIN(minute_ms) lo,MAX(minute_ms) hi FROM minute WHERE symbol=? GROUP BY segment)
        SELECT g.id,g.symbol,MAX(g.start_ms,r.lo) start_ms,MIN(g.end_ms,r.hi+60000) end_ms,g.n,g.start_reason,g.end_reason
        FROM segments g JOIN retained r ON g.id=r.segment
        WHERE g.symbol=? AND MIN(g.end_ms,r.hi+60000)>=? AND MAX(g.start_ms,r.lo)<? ORDER BY start_ms''',db,params=(s,s,start,end))

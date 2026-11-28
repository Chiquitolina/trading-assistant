"""V3.2: descriptive, closed-bar POST paths, separate additive tables in V3.1 DB.
The reference is the confirmation close, not an executable fill. No PRE mutation.
"""
import shutil
import sqlite3
from contextlib import closing
from collections import defaultdict
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_registry import UPPER, unpack, pack

HORIZONS=(5,10,15,30,60,120)
MAX_BARS=HORIZONS[-1]
GRACE=24
SCHEMA='''
CREATE TABLE IF NOT EXISTS post_bars (
 symbol TEXT NOT NULL, tf TEXT NOT NULL, close_ms INTEGER NOT NULL, payload BLOB NOT NULL,
 PRIMARY KEY(symbol,tf,close_ms));
CREATE TABLE IF NOT EXISTS post_tracking (
 event_id TEXT PRIMARY KEY, tf TEXT NOT NULL, state TEXT NOT NULL,
 contiguous INTEGER NOT NULL, reference REAL NOT NULL, updated_close_ms INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS post_tracking_state ON post_tracking(tf,state);
CREATE INDEX IF NOT EXISTS post_events_tf_confirmed ON events(tf,confirmed_ms);
CREATE TABLE IF NOT EXISTS post_metrics (
 event_id TEXT NOT NULL, horizon INTEGER NOT NULL, directional_return REAL NOT NULL,
 raw_return REAL NOT NULL, mfe REAL NOT NULL, mae REAL NOT NULL,
 mfe_bar INTEGER, mae_bar INTEGER, PRIMARY KEY(event_id,horizon));
'''

def status_key(tf): return f'rsi-market:v32:post:{tf}:status'

def outcome(bars,reference,short):
    """Percentages; excursions floored at zero; ties use first bar. Bar index is 1-based."""
    sign=-1 if short else 1
    raw=100*(bars[-1]['close']/reference-1)
    favorable=[sign*100*(b['low' if short else 'high']/reference-1) for b in bars]
    adverse=[-sign*100*(b['high' if short else 'low']/reference-1) for b in bars]
    mfe=max(0,max(favorable)); mae=max(0,max(adverse))
    return (sign*raw,raw,mfe,mae,favorable.index(mfe)+1 if mfe>0 else None,adverse.index(mae)+1 if mae>0 else None)

class Lifecycle:
    def __init__(self,registry): self.registry=registry
    def advance(self,tf,target,bars_by_symbol):
        """Reuse exact-target canonical suffixes already read by worker. Never skip a missing bar."""
        reg=self.registry
        if not reg.path.exists(): raise OSError('Registry missing')
        if shutil.disk_usage(reg.path.parent).free<reg.min_free or reg.size()>=reg.max_bytes:
            raise OSError('POST paused: registry storage guard')
        step=TF_MS[tf]; counts=defaultdict(int)
        with closing(sqlite3.connect(reg.path,timeout=3)) as c:
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA journal_mode=WAL'); c.execute('PRAGMA synchronous=FULL')
            c.executescript(SCHEMA)
            page=c.execute('PRAGMA page_size').fetchone()[0]
            c.execute(f'PRAGMA max_page_count={reg.max_bytes//page}')
            with c:
                events=c.execute('''SELECT e.event_id,e.symbol,e.kind,e.confirmed_ms,t.reference,t.contiguous
                    FROM events e LEFT JOIN post_tracking t ON t.event_id=e.event_id
                    WHERE e.tf=? AND e.confirmed_ms<=? AND (t.state IS NULL OR (t.state IN ('TRACKING','GAP') AND t.updated_close_ms<=?))''',(tf,target,target)).fetchall()
                groups=defaultdict(list)
                for e in events: groups[e['symbol']].append(e)
                for symbol,es in groups.items():
                    intervals=[(e['confirmed_ms']+step,min(target,e['confirmed_ms']+MAX_BARS*step)) for e in es]
                    lo=min(a for a,b in intervals); hi=max(b for a,b in intervals)
                    available={r[0]:unpack(r[1]) for r in c.execute('SELECT close_ms,payload FROM post_bars WHERE symbol=? AND tf=? AND close_ms BETWEEN ? AND ?',(symbol,tf,lo,hi))}
                    # A single physical candle shared by all overlapping events/RSI periods.
                    for b in bars_by_symbol.get(symbol,()):
                        close=b['timestamp']+step
                        if close not in available and close<=target and any(lo<=close<=hi for lo,hi in intervals):
                            c.execute('INSERT OR IGNORE INTO post_bars VALUES (?,?,?,?)',(symbol,tf,close,pack(b)))
                            available[close]=b
                    for e in es:
                        eid=e['event_id']; confirmed=e['confirmed_ms']; ref=e['reference']
                        if ref is None:
                            payload=unpack(c.execute('SELECT payload FROM events WHERE event_id=?',(eid,)).fetchone()[0]); ref=payload['evidence'][-1]['close']
                        due=min(MAX_BARS,(target-confirmed)//step)
                        path=[]
                        for i in range(1,due+1):
                            b=available.get(confirmed+i*step)
                            if b is None: break
                            path.append(b)
                        n=len(path)
                        if n==MAX_BARS: state='COMPLETED'
                        elif n<due: state='INCOMPLETE' if target>=confirmed+(MAX_BARS+GRACE)*step else 'GAP'
                        else: state='TRACKING'
                        old=e['contiguous'] or 0
                        for h in HORIZONS:
                            if old<h<=n:
                                c.execute('INSERT OR IGNORE INTO post_metrics VALUES (?,?,?,?,?,?,?,?)',(eid,h,*outcome(path[:h],ref,e['kind'] in UPPER)))
                        c.execute('''INSERT INTO post_tracking VALUES (?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                            state=excluded.state,contiguous=excluded.contiguous,updated_close_ms=excluded.updated_close_ms''',(eid,tf,state,n,ref,target))
                        counts[state]+=1
        return dict(counts)

def read_post(conn,event_id):
    """Read-only; only continuous confirmed path, never expose bars beyond tracking cursor."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='post_tracking'").fetchone(): return None,[],[]
    t=conn.execute('SELECT * FROM post_tracking WHERE event_id=?',(event_id,)).fetchone()
    if t is None: return None,[],[]
    e=conn.execute('SELECT symbol,tf,confirmed_ms FROM events WHERE event_id=?',(event_id,)).fetchone()
    step=TF_MS[e['tf']]
    path=[unpack(r[0]) for r in conn.execute('SELECT payload FROM post_bars WHERE symbol=? AND tf=? AND close_ms>? AND close_ms<=? ORDER BY close_ms',(e['symbol'],e['tf'],e['confirmed_ms'],e['confirmed_ms']+t['contiguous']*step))]
    metrics=[dict(r) for r in conn.execute('SELECT horizon,directional_return,raw_return,mfe,mae,mfe_bar,mae_bar FROM post_metrics WHERE event_id=? AND horizon<=? ORDER BY horizon',(event_id,t['contiguous']))]
    return dict(t),path,metrics

def aggregate(conn,start,end,tf,period,kind,horizon):
    """Separate late observations; denominator includes all selected events, no pending as losses."""
    if horizon not in HORIZONS: raise ValueError('Invalid horizon')
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='post_metrics'").fetchone(): return []
    return [dict(r) for r in conn.execute('''SELECT e.tf,e.period,e.kind,
      CASE WHEN e.observed_close_ms=e.confirmed_ms THEN 'ON_CONFIRMATION_CLOSE' ELSE 'LATE_OBSERVATION' END AS discovery,
      COUNT(*) AS events,COUNT(m.event_id) AS evaluated,AVG(m.directional_return) AS avg_return,
      AVG(m.mfe) AS avg_mfe,AVG(m.mae) AS avg_mae,
      AVG(CASE WHEN m.event_id IS NOT NULL THEN CASE WHEN m.directional_return>0 THEN 100.0 ELSE 0.0 END END) AS positive_pct
      FROM events e LEFT JOIN post_metrics m ON m.event_id=e.event_id AND m.horizon=?
      WHERE e.first_seen_ms>=? AND e.first_seen_ms<? AND (? IS NULL OR e.tf=?) AND (? IS NULL OR e.period=?) AND (? IS NULL OR e.kind=?)
      GROUP BY e.tf,e.period,e.kind,discovery ORDER BY e.tf,e.period,e.kind,discovery''',(horizon,start,end,tf,tf,period,period,kind,kind))]

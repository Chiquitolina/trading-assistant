"""Read-only replay of archived V1 snapshots. No Redis or network dependency."""
import gzip
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from engine.live.data.rsi_market_core import TF_MS, PERIODS, metrics

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ARCHIVE = ROOT / 'reports/rsi_market_v1/snapshots.sqlite3'
MAX_WINDOW = 240

@contextmanager
def open_archive(path=DEFAULT_ARCHIVE):
    # mode=ro never creates a missing archive; WAL reads share the writer's database.
    conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=3)
    try:
        conn.execute('PRAGMA query_only=ON')
        yield conn
    finally:
        conn.close()


def catalog(conn):
    return {tf: dict(first=first,last=last,count=count) for tf,first,last,count in conn.execute(
        'SELECT tf,MIN(close_ms),MAX(close_ms),COUNT(*) FROM snapshots GROUP BY tf') if tf in TF_MS}


def closes(conn,tf,start_ms,end_ms):
    if tf not in TF_MS or start_ms>end_ms or end_ms-start_ms>86400000:
        raise ValueError('Expected supported timeframe and at most one day')
    return [r[0] for r in conn.execute('SELECT close_ms FROM snapshots WHERE tf=? AND close_ms>=? AND close_ms<? ORDER BY close_ms',(tf,start_ms,end_ms))]


def decode(tf,ts,blob):
    s=json.loads(gzip.decompress(blob))
    if s.get('version')!=1 or s.get('tf')!=tf or s.get('close_ms')!=ts or ts%TF_MS[tf]:
        raise ValueError(f'Invalid V1 snapshot identity: {tf}/{ts}')
    rows=s.get('rows')
    if not isinstance(rows,list) or s.get('received')!=len(rows) or len({r['symbol'] for r in rows})!=len(rows):
        raise ValueError(f'Invalid V1 snapshot rows: {tf}/{ts}')
    return s


def exact(conn,tf,ts):
    if tf not in TF_MS or ts%TF_MS[tf]: raise ValueError('Invalid timeframe/boundary')
    r=conn.execute('SELECT payload FROM snapshots WHERE tf=? AND close_ms=?',(tf,ts)).fetchone()
    return decode(tf,ts,r[0]) if r else None


def matrix_at(conn,anchor):
    # The selected close is a market-time anchor, not a historical ingestion timestamp.
    # No forward filling when the expected boundary is missing.
    return {tf:exact(conn,tf,anchor//step*step) for tf,step in TF_MS.items()}


def history(conn,tf,anchor,period,low,high,symbol,count=120):
    if tf not in TF_MS or period not in PERIODS or not 1<=count<=MAX_WINDOW or not 0<=low<high<=100:
        raise ValueError('Invalid replay parameters')
    step=TF_MS[tf]
    if anchor%step: raise ValueError('Invalid anchor boundary')
    start=anchor-(count-1)*step
    result=[]
    cursor=iter(conn.execute('SELECT close_ms,payload FROM snapshots WHERE tf=? AND close_ms BETWEEN ? AND ? ORDER BY close_ms',(tf,start,anchor)))
    item=next(cursor,None)
    for ts in range(start,anchor+1,step):
        if item is None or item[0]!=ts:
            result.append(dict(close_ms=ts,available=False)); continue
        s=decode(tf,ts,item[1]); m=metrics(s['rows'],period,low,high)
        n=m['valid']; row=next((r for r in s['rows'] if r['symbol']==symbol),{})
        result.append(dict(close_ms=ts,available=True,expected=s['expected'],valid=n,
            mean=m['mean'],median=m['median'],breadth=m['above50'],rising=m['rising'],dispersion=m['dispersion'],
            overbought=100*m['overbought']/n if n else None,oversold=100*m['oversold']/n if n else None,
            coverage=100*n/s['expected'] if s['expected'] else None,
            asset_rsi=row.get(f'rsi_{period}'),asset_price=row.get('price')))
        item=next(cursor,None)
    return result

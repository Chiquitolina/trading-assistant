"""V3.1 immutable first-observation registry. No POST, no historical reconstruction."""
import gzip
import json
import os
import shutil
import sqlite3
from bisect import bisect_left, bisect_right
from contextlib import closing, contextmanager
from pathlib import Path

from engine.live.data.rsi_market_core import PERIODS, TF_MS

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / 'reports/rsi_market_v31/events.sqlite3'
KINDS = ('BEARISH_DIVERGENCE', 'BULLISH_DIVERGENCE', 'UPPER_PLATEAU', 'LOWER_PLATEAU')
UPPER = ('BEARISH_DIVERGENCE', 'UPPER_PLATEAU')
GIB = 1024**3


def registry_path():
    return Path(os.getenv('RSI_REGISTRY_PATH', str(DEFAULT_PATH)))


def registry_status_key(tf):
    return f'rsi-market:v31:registry:{tf}:status'


SCHEMA = '''
CREATE TABLE IF NOT EXISTS events (
 event_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, tf TEXT NOT NULL,
 period INTEGER NOT NULL, kind TEXT NOT NULL, confirmed_ms INTEGER NOT NULL,
 first_seen_ms INTEGER NOT NULL, observed_close_ms INTEGER NOT NULL,
 source_id TEXT, first_rsi REAL NOT NULL, min_rsi REAL NOT NULL, max_rsi REAL NOT NULL,
 price_change_pct REAL NOT NULL, rsi_change REAL NOT NULL,
 payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS events_observed ON events(first_seen_ms DESC,event_id);
CREATE INDEX IF NOT EXISTS events_filter ON events(tf,period,first_seen_ms DESC,event_id);
CREATE TABLE IF NOT EXISTS checkpoints (
 tf TEXT PRIMARY KEY, close_ms INTEGER NOT NULL, observed_ms INTEGER NOT NULL,
 scanned INTEGER NOT NULL, expected INTEGER NOT NULL, candidates INTEGER NOT NULL,
 inserted INTEGER NOT NULL, source_id TEXT
);
'''


def pack(obj):
    return gzip.compress(json.dumps(obj, allow_nan=False, separators=(',', ':')).encode(), compresslevel=3)


def unpack(blob):
    return json.loads(gzip.decompress(blob))


def evidence_for(event, bars, series):
    """Exact RSI series from the scan, not recomputed from a truncated chart."""
    step = TF_MS[event['tf']]
    first = min(min(a['rsi_close_ms'], a['price_close_ms']) for a in event['anchors'])
    start = first - 20 * step
    end = event['confirmed_ms']
    return [dict(b, rsi=r) for b,r in zip(bars,series) if start <= b['timestamp']+step <= end]


def validate(event, evidence, snap):
    step = TF_MS[event['tf']]
    if event['tf'] != snap['tf'] or event['period'] not in PERIODS or event['kind'] not in KINDS:
        raise ValueError('invalid event identity')
    end = event['confirmed_ms']
    if not end <= snap['close_ms'] <= snap['generated_ms']:
        raise ValueError('future event or observation')
    times = [b['timestamp']+step for b in evidence]
    if not times or times[-1] != end or any(b-a != step for a,b in zip(times,times[1:])):
        raise ValueError('invalid evidence interval')
    by_time = dict(zip(times,evidence))
    field = 'high' if event['kind'] in UPPER else 'low'
    for a in event['anchors']:
        if by_time[a['rsi_close_ms']]['rsi'] != a['rsi'] or by_time[a['price_close_ms']][field] != a['price']:
            raise ValueError('anchor/evidence mismatch')


class Registry:
    def __init__(self,path=None,min_free=2*GIB,max_bytes=2*GIB):
        self.path = Path(path if path is not None else registry_path())
        self.min_free = min_free
        self.max_bytes = max_bytes
        if min_free < 0 or max_bytes < 1024*1024:
            raise ValueError('invalid registry storage limits')

    def size(self):
        return sum(p.stat().st_size for p in (self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-shm')) if p.exists())

    def save(self,snap,scans,market):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(self.path.parent).free < self.min_free:
            raise OSError('Registry paused: free disk below configured minimum')
        if self.size() >= self.max_bytes:
            raise OSError('Registry paused: configured size limit reached')
        values={p:sorted(r[f'rsi_{p}'] for r in market['rows'] if r.get(f'rsi_{p}') is not None) for p in PERIODS}
        rows={r['symbol']:r for r in market['rows']}
        inserted=0
        with closing(sqlite3.connect(self.path,timeout=3)) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=FULL')
            from engine.live.data.rsi_market_post_rsi import SEED_SCHEMA, valid_seed
            conn.executescript(SCHEMA+SEED_SCHEMA)
            page=conn.execute('PRAGMA page_size').fetchone()[0]
            conn.execute(f'PRAGMA max_page_count={self.max_bytes//page}')
            with conn:
                for e in snap['events']:
                    if conn.execute('SELECT 1 FROM events WHERE event_id=?',(e['event_id'],)).fetchone():
                        continue
                    ev=scans[e['symbol']]['evidence'][e['event_id']]
                    validate(e,ev,snap)
                    vals=[a['rsi'] for a in e['anchors']]; p=e['period']; pool=values[p]
                    v=rows.get(e['symbol'],{}).get(f'rsi_{p}')
                    rank=(100*(bisect_left(pool,v)+bisect_right(pool,v))/(2*len(pool))) if v is not None and pool else None
                    payload=dict(registry_version=31,detector_version=3,event=e,evidence=ev,
                        first_seen_ms=snap['generated_ms'],observed_close_ms=snap['close_ms'],source_id=snap['source_id'],
                        observation_context=dict(market_rsi=market['metrics'][str(p)]['mean'],symbol_rsi=v,percentile=rank,market_valid=len(pool),expected=snap['expected']),
                        discovery='ON_CONFIRMATION_CLOSE' if e['confirmed_ms']==snap['close_ms'] else 'LATE_OBSERVATION')
                    cursor=conn.execute('INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (e['event_id'],e['symbol'],e['tf'],p,e['kind'],e['confirmed_ms'],snap['generated_ms'],snap['close_ms'],snap['source_id'],vals[0],min(vals),max(vals),e['price_change_pct'],e['rsi_change'],pack(payload)))
                    inserted+=cursor.rowcount
                    seed=scans[e['symbol']].get('seeds',{}).get(e['event_id'])
                    if cursor.rowcount and seed and valid_seed(seed,ev):
                        conn.execute('INSERT OR IGNORE INTO post_rsi_seed VALUES (?,?,?)',(e['event_id'],'ORIGINAL_SEED',pack(seed)))
                conn.execute('''INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(tf) DO UPDATE SET
                 close_ms=excluded.close_ms,observed_ms=excluded.observed_ms,scanned=excluded.scanned,
                 expected=excluded.expected,candidates=excluded.candidates,inserted=excluded.inserted,source_id=excluded.source_id''',
                 (snap['tf'],snap['close_ms'],snap['generated_ms'],snap['scanned'],snap['expected'],len(snap['events']),inserted,snap['source_id']))
        return inserted


@contextmanager
def open_registry(path=None):
    path=Path(path if path is not None else registry_path())
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        yield conn


def event_filter(start, end, tf=None, period=None, kinds=KINDS, symbol='', low=15, high=85,
                 extreme=True, require_all=False):
    if start>=end or not 0<=low<high<=100:
        raise ValueError('invalid registry filters')
    if tf is not None and tf not in TF_MS or period is not None and period not in PERIODS or any(k not in KINDS for k in kinds):
        raise ValueError('invalid event filter')
    if not kinds: return " WHERE 0",[]
    clauses=['first_seen_ms>=?','first_seen_ms<?','kind IN ('+','.join('?' for _ in kinds)+')']; args=[start,end,*kinds]
    if tf: clauses.append('tf=?'); args.append(tf)
    if period: clauses.append('period=?'); args.append(period)
    if symbol: clauses.append('instr(symbol,?)>0'); args.append(symbol.upper())
    if extreme:
        if require_all:
            clauses.append("((kind IN ('BEARISH_DIVERGENCE','UPPER_PLATEAU') AND min_rsi>=?) OR (kind IN ('BULLISH_DIVERGENCE','LOWER_PLATEAU') AND max_rsi<=?))"); args.extend([high,low])
        else:
            clauses.append("((kind='BEARISH_DIVERGENCE' AND first_rsi>=?) OR (kind='BULLISH_DIVERGENCE' AND first_rsi<=?) OR (kind='UPPER_PLATEAU' AND min_rsi>=?) OR (kind='LOWER_PLATEAU' AND max_rsi<=?))"); args.extend([high,low,high,low])
    where=' WHERE '+' AND '.join(clauses)
    return where,args


def search(conn, start, end, tf=None, period=None, kinds=KINDS, symbol='', low=15, high=85,
           extreme=True, require_all=False, page=0, limit=100):
    if page<0 or not 1<=limit<=200: raise ValueError('invalid registry pagination')
    where,args=event_filter(start,end,tf,period,kinds,symbol,low,high,extreme,require_all)
    total=conn.execute('SELECT COUNT(*) FROM events'+where,args).fetchone()[0]
    data=conn.execute('SELECT event_id,symbol,tf,period,kind,confirmed_ms,first_seen_ms,observed_close_ms,first_rsi,price_change_pct,rsi_change FROM events'+where+' ORDER BY first_seen_ms DESC,event_id LIMIT ? OFFSET ?',args+[limit,page*limit])
    return total,[dict(r) for r in data]


def get_event(conn,event_id):
    r=conn.execute('SELECT payload FROM events WHERE event_id=?',(event_id,)).fetchone()
    return unpack(r[0]) if r else None

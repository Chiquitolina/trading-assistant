"""P02 prospective capture in the existing research lane. No orders or fills."""
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from engine.live.data.rsi_market_core import wilder_bundle
from engine.live.data.rsi_market_post_rsi import rsi, update
from engine.live.data.rsi_pump_p02_live_v1 import FILTER, matches
from engine.live.data.rsi_pump_divergence_v2 import STEP

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / 'reports/rsi_pump_p02_v2/events.sqlite3'
STATUS = 'rsi-market:pump-p02:v2:registry:status'
HORIZONS = (1,3,5,10,15,30,60,120)
POST_N = 120
SCHEMA = '''
CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, symbol TEXT NOT NULL,
 h1_ms INTEGER NOT NULL, close_ms INTEGER NOT NULL, published_ms INTEGER NOT NULL,
 payload TEXT NOT NULL, gain REAL NOT NULL, loss REAL NOT NULL, prev REAL NOT NULL,
 n INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'TRACKING', reason TEXT,
 UNIQUE(symbol,h1_ms));
CREATE TABLE IF NOT EXISTS post(event_id TEXT NOT NULL, close_ms INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(event_id,close_ms));
CREATE TABLE IF NOT EXISTS coverage(run_id TEXT NOT NULL, close_ms INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(run_id,close_ms));
CREATE INDEX IF NOT EXISTS events_state ON events(state,close_ms);
'''

def dump(x): return json.dumps(x,allow_nan=False,separators=(',',':'))

def post_bar(b):
    return {k:b.get(k) for k in ('open','high','low','close','volume','quote_volume')}

def seed_for(event,bars):
    if not bars or bars[-1]['timestamp']+STEP!=event['close_ms']: raise ValueError('missing exact captured seed')
    series,states=wilder_bundle([b['close'] for b in bars],periods=(6,),include_states=True)
    g,l=states[6][-1]; pre=event['evidence']
    if not pre or pre[-1]['timestamp']!=event['close_ms'] or pre[-1]['close']!=bars[-1]['close'] or abs(series[6][-1]-event['h2_rsi'])>1e-8: raise ValueError('seed mismatch')
    return g,l,bars[-1]['close']

def transitions(e,bars):
    out=[]; confirmed=False; rejected=False
    for i,b in enumerate(bars[:5],1):
        t=b['timestamp']
        if i<=2 and b['high']>=e['h2_price'] and not confirmed:
            out.append(dict(stage='INVALIDATED',close_ms=t)); break
        if i<=2:
            out.append(dict(stage=f'CONFIRM_{i}',close_ms=t)); confirmed=i==2
        if not rejected and b['close']<e['h2_low']:
            out.append(dict(stage='REJECTION',close_ms=t));rejected=True
        if confirmed and rejected:break
    return out

def excursions(e,bars,published):
    rows=[]
    # POST timestamps are exclusive closes. First usable open is strictly
    # after the Redis acknowledgement, not an assumed executable quote.
    for ref,offset in [('SIGNAL_NEXT_OPEN',0),('AFTER_PUBLISH_OPEN',max(0,(published-e['close_ms'])//STEP+1))]:
        for n in HORIZONS:
            part=bars[offset:offset+n]
            if len(part)!=n: continue
            p=part[0]['open']; rows.append(dict(reference=ref,horizon_min=n,entry_open_ms=part[0]['timestamp']-STEP,entry_price=p,mfe_pct=max(0,100*(1-min(b['low'] for b in part)/p)),mae_pct=max(0,100*(max(b['high'] for b in part)/p-1)),return_pct=100*(1-part[-1]['close']/p)))
    return rows

class P02Registry:
    def __init__(self,path=PATH,max_bytes=256*1024**2,min_free=2*1024**3):
        self.path=Path(path);self.max_bytes=max_bytes;self.min_free=min_free
    def advance(self,capture,bars_by_symbol):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        size=sum(p.stat().st_size for p in [self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-shm')] if p.exists())
        if size>=self.max_bytes or shutil.disk_usage(self.path.parent).free<self.min_free:raise OSError('P02 storage guard')
        target=capture['close_ms']; inserted=appended=duplicates=excluded=0
        with closing(sqlite3.connect(self.path,timeout=3)) as c:
            c.row_factory=sqlite3.Row;c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA synchronous=FULL');c.executescript(SCHEMA)
            with c:
                for event in capture['published_events']:
                    if capture['bootstrap'] or event['close_ms']!=target or not matches(event) or not target<=event['published_ms']<target+STEP:
                        excluded+=1;continue
                    if c.execute('SELECT 1 FROM events WHERE symbol=? AND h1_ms=?',(event['symbol'],event['h1_ms'])).fetchone():duplicates+=1;continue
                    g,l,prev=seed_for(event,bars_by_symbol.get(event['symbol'],[]))
                    payload=dict(event,origin='LIVE_PUBLISHED',run_id=capture['run_id'],source_id=capture['source_id'],early_epoch=capture['early_epoch'],filters=FILTER,wilder_seed=dict(gain=g,loss=l,close=prev))
                    c.execute('INSERT INTO events(event_id,symbol,h1_ms,close_ms,published_ms,payload,gain,loss,prev) VALUES(?,?,?,?,?,?,?,?,?)',(event['event_id'],event['symbol'],event['h1_ms'],target,event['published_ms'],dump(payload),g,l,prev));inserted+=1
                for row in c.execute("SELECT * FROM events WHERE state='TRACKING' AND close_ms<?",(target,)).fetchall():
                    data=bars_by_symbol.get(row['symbol'],[]); index={b['timestamp']+STEP:b for b in data}; n=row['n'];g,l,prev=row['gain'],row['loss'],row['prev'];end=row['close_ms'];state='TRACKING';reason=None
                    # Don't silently overwrite a captured candle after a correction.
                    last=index.get(end+n*STEP)
                    if last is not None:
                        old=c.execute('SELECT payload FROM post WHERE event_id=? AND close_ms=?',(row['event_id'],end+n*STEP)).fetchone() if n else None
                        original=json.loads(old['payload']) if old else json.loads(row['payload'])['evidence'][-1]
                        if any(last[k]!=original[k] for k in ('open','high','low','close','volume')):state='INCOMPLETE';reason='CAPTURED_BAR_CHANGED'
                    if state=='TRACKING':
                        while n<POST_N and end+(n+1)*STEP<=target:
                            t=end+(n+1)*STEP;b=index.get(t)
                            if b is None:break
                            g,l=update(g,l,b['close']-prev,6);prev=b['close'];n+=1;appended+=1
                            p=dict(post_bar(b),timestamp=t,rsi=rsi(g,l),observed_close_ms=target,observed_source_id=capture['source_id'],origin='CAPTURED_CLOSE' if t==target else 'RECOVERED_HISTORY')
                            c.execute('INSERT INTO post VALUES(?,?,?)',(row['event_id'],t,dump(p)))
                        if n==POST_N:state='COMPLETED'
                        elif target>=end+(POST_N+400)*STEP:state='INCOMPLETE';reason='UNRECOVERED_GAP'
                        elif target>end+n*STEP:reason='WAITING_FOR_GAP'
                    c.execute('UPDATE events SET gain=?,loss=?,prev=?,n=?,state=?,reason=? WHERE event_id=?',(g,l,prev,n,state,reason,row['event_id']))
                audit={k:v for k,v in capture.items() if k!='published_events'};audit.update(published_events=len(capture['published_events']),inserted=inserted,duplicates=duplicates,excluded=excluded,appended=appended)
                c.execute('INSERT OR IGNORE INTO coverage VALUES(?,?,?)',(capture['run_id'],target,dump(audit)))
            counts=dict(c.execute('SELECT state,count(*) FROM events GROUP BY state').fetchall())
        return dict(inserted=inserted,appended=appended,duplicates=duplicates,excluded=excluded,states=counts)

def read_events(path=PATH,limit=500):
    p=Path(path)
    if not p.is_file():return []
    with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
        c.row_factory=sqlite3.Row
        return [dict(json.loads(r['payload']),post_state=r['state'],post_count=r['n'],post_reason=r['reason']) for r in c.execute('SELECT * FROM events ORDER BY close_ms DESC,event_id LIMIT ?',(limit,))]

def read_post(event_id,path=PATH):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
        return [json.loads(r[0]) for r in c.execute('SELECT payload FROM post WHERE event_id=? ORDER BY close_ms',(event_id,))]

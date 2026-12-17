"""LUX LIVE V1.2, public Binance USD-M aggTrades capture. No order API."""
import argparse
import asyncio
from dataclasses import dataclass
import fcntl
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import time
import uuid

VERSION='UQ_LUX_HORIZONTAL_LIVE_V12'
ROOT=Path('reports/quant_features_v1')
RADAR=ROOT/'lux_horizontal_live_v11'
OUT=ROOT/'lux_horizontal_live_v12'
WS='wss://fstream.binance.com/market/stream'
MIN=60_000
BIN_MS=5000
LOG_BP=math.log1p(.0001)
SYMBOL_RE=re.compile(r'[A-Z0-9\u3400-\u4DBF\u4E00-\u9FFF]+USDT')
PRIORITY={'CONTACTO_NUEVO':0,'APROXIMACION_NUEVA':0,'CRUCE_MUESTREADO':1,'ACERCANDOSE':1,
          'RECHAZO_MUESTREADO':2,'SALIDA_BANDA':2,'CONTACTO_INICIAL':3,'CONTACTO_PERSISTENTE':3}
DDL_BINS="""CREATE TABLE IF NOT EXISTS bubbles(symbol TEXT,bucket_ms INTEGER,segment TEXT,side TEXT,price_bin INTEGER,
 base REAL,quote REAL,n INTEGER,max_agg_quote REAL,low REAL,high REAL,
 PRIMARY KEY(symbol,bucket_ms,segment,side,price_bin)) WITHOUT ROWID"""
DDL_MIN="""CREATE TABLE IF NOT EXISTS minute(symbol TEXT,minute_ms INTEGER,segment TEXT,
 buy REAL,sell REAL,n INTEGER,low REAL,high REAL,
 first_ms INTEGER,first_id INTEGER,open REAL,last_ms INTEGER,last_id INTEGER,close REAL,
 PRIMARY KEY(symbol,minute_ms,segment)) WITHOUT ROWID"""


def now_ms():return time.time_ns()//1_000_000


def valid_symbol(s):return isinstance(s,str) and bool(SYMBOL_RE.fullmatch(s))


def readj(p):
    try:return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError,ValueError):return None


def writej(p,d):
    p=Path(p);tmp=p.with_name(p.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    tmp.replace(p)


def pricebin(p):return math.floor(math.log(p)/LOG_BP)


@dataclass(frozen=True)
class Trade:
    symbol:str
    aid:int
    time_ms:int
    price:float
    qty:float
    side:str

    @property
    def quote(self):return self.price*self.qty


def parse_trade(raw):
    """Decode standard or combined aggTrade. m=true => seller is taker."""
    if not isinstance(raw,dict):return None
    x=raw.get('data',raw)
    if not isinstance(x,dict) or x.get('e')!='aggTrade':return None
    if x.get('st',1) not in (1,'1'):return None
    try:
        s=x['s'];a=int(x['a']);t=int(x['T']);p=float(x['p']);q=float(x['q']);m=x['m']
        if not valid_symbol(s) or a<0 or t<=0 or not isinstance(m,bool):return None
        if not all(math.isfinite(v) and v>0 for v in (p,q,p*q)):return None
        return Trade(s,a,t,p,q,'SELL' if m else 'BUY')
    except (KeyError,TypeError,ValueError,OverflowError):return None


def candidates(snap,now,dist):
    if not isinstance(snap,dict) or snap.get('version')!='UQ_LUX_HORIZONTAL_LIVE_V11' or not snap.get('source_ok'):
        return {},False
    created=snap.get('created_ms',0)
    if not -5000<=now-created<=40000:return {},False
    cut=((now-5000)//1_800_000)*1_800_000
    best={}
    for r in snap.get('rows',[]):
        if (r.get('source')!='V2' or r.get('structure_ms')!=cut or
                not -5000<=now-r.get('quote_ms',0)<=60000 or not valid_symbol(r.get('symbol'))):
            continue
        d=r.get('distance_pct')
        if not isinstance(d,(float,int)) or not math.isfinite(d) or not 0<=d<=dist:continue
        s=r['symbol'];key=(PRIORITY.get(r.get('state'),4),d,s)
        if s not in best or key<best[s][0]:best[s]=(key,r)
    return best,True


class Watchlist:
    """Manual pins have precedence; cap and minimum dwell prevent subscription thrashing."""
    def __init__(self,pins,limit,dist=1.,dwell=120_000,hold=300_000):
        self.pins=list(dict.fromkeys(pins));self.limit=limit;self.dist=dist
        self.dwell=dwell;self.hold=hold;self.since={};self.near_at={}

    def choose(self,snap,now,request=None):
        near,fresh=candidates(snap,now,self.dist)
        for s in near:self.near_at[s]=now
        manual=None
        if isinstance(request,dict):
            s=request.get('symbol');created=request.get('created_ms');until=request.get('until_ms')
            if valid_symbol(s) and isinstance(created,int) and isinstance(until,int) and -5000<=now-created<=30*MIN and now<until<=created+30*MIN:
                manual=s
        rank=[]
        def add(s):
            if s not in rank and len(rank)<self.limit:rank.append(s)
        for s in self.pins:add(s)
        if manual:add(manual)
        # Hold recent subscriptions and post-contact window. Manual pin can displace these.
        for s,t in sorted(self.since.items(),key=lambda z:z[1]):
            if now-t<self.dwell or (s not in near and now-self.near_at.get(s,0)<self.hold):add(s)
        for s,(_,r) in sorted(near.items(),key=lambda item:item[1][0]):add(s)
        self.since={s:self.since.get(s,now) for s in rank}
        self.near_at={s:t for s,t in self.near_at.items() if now-t<self.hold or s in self.since}
        why={s:('FIJO' if s in self.pins else 'MANUAL' if s==manual else 'RADAR' if s in near else 'SEGUIMIENTO') for s in rank}
        return rank,why,near,fresh


class Store:
    """Persist 5s/1bp executed-notional cells and observed 1m price/flow, not raw tape."""
    def __init__(self,path):
        self.path=Path(path)
        self.db=sqlite3.connect(self.path,timeout=10)
        self.db.execute('PRAGMA auto_vacuum=INCREMENTAL')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.execute(DDL_BINS);self.db.execute(DDL_MIN)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS watermarks(symbol TEXT PRIMARY KEY,aid INTEGER,t INTEGER);
        CREATE TABLE IF NOT EXISTS segments(id TEXT PRIMARY KEY,symbol TEXT,start_ms INTEGER,end_ms INTEGER,
            n INTEGER,start_reason TEXT,end_reason TEXT);
        CREATE INDEX IF NOT EXISTS segments_time ON segments(symbol,start_ms,end_ms);
        CREATE INDEX IF NOT EXISTS bubbles_time ON bubbles(bucket_ms);
        CREATE INDEX IF NOT EXISTS minute_time ON minute(minute_ms);
        CREATE TABLE IF NOT EXISTS radar_events(id TEXT PRIMARY KEY,symbol TEXT,kind TEXT,observed_ms INTEGER,context TEXT);
        CREATE INDEX IF NOT EXISTS radar_events_time ON radar_events(symbol,observed_ms);
        """)
        current=self.db.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if current and current[0]!=VERSION:raise ValueError('Incompatible V1.2 database. Use another --out.')
        self.db.execute("INSERT OR IGNORE INTO meta VALUES('version',?)",(VERSION,))
        self.db.execute("UPDATE segments SET end_reason='REINICIO' WHERE end_reason IS NULL")
        self.db.commit()
        self.water={s:(a,t) for s,a,t in self.db.execute('SELECT * FROM watermarks')}
        self.changed=set();self.open={};self.seg_dirty={};self.buffer={};self.minutes={}
        self.counters=dict(accepted=0,duplicate_or_old=0,suspected_gap=0,invalid=0)

    def _start(self,x,reason):
        seg=dict(id=uuid.uuid4().hex,symbol=x.symbol,start_ms=x.time_ms,end_ms=x.time_ms,
                 n=0,start_reason=reason,end_reason=None)
        self.open[x.symbol]=seg;self.seg_dirty[seg['id']]=seg
        return seg

    def close_symbol(self,s,reason):
        seg=self.open.pop(s,None)
        if seg:
            seg['end_reason']=reason;self.seg_dirty[seg['id']]=seg

    def close_all(self,reason):
        for s in list(self.open):self.close_symbol(s,reason)
        self.flush()

    def add(self,x,now=None):
        if now is not None and not -5000<=now-x.time_ms<=60_000:
            self.counters['invalid']+=1;self.close_symbol(x.symbol,'TRADE_TARDE_O_FUTURO');return False
        prev=self.water.get(x.symbol)
        if prev is not None and x.aid<=prev[0]:
            self.counters['duplicate_or_old']+=1;return False
        seg=self.open.get(x.symbol)
        reason='SUSCRIPCION_O_RECONEXION'
        if seg and prev and x.aid!=prev[0]+1:
            self.counters['suspected_gap']+=1;self.close_symbol(x.symbol,'SALTO_ID');seg=None;reason='SALTO_ID'
        if seg and prev and x.time_ms<prev[1]-1000:
            self.close_symbol(x.symbol,'RETROCESO_TIMESTAMP');seg=None;reason='RETROCESO_TIMESTAMP'
        if not seg:seg=self._start(x,reason)
        seg['end_ms']=max(seg['end_ms'],x.time_ms);seg['n']+=1;self.seg_dirty[seg['id']]=seg
        self.water[x.symbol]=(x.aid,x.time_ms);self.changed.add(x.symbol)
        bkey=(x.symbol,x.time_ms//BIN_MS*BIN_MS,seg['id'],x.side,pricebin(x.price))
        b=self.buffer.get(bkey)
        if b is None:self.buffer[bkey]=[x.qty,x.quote,1,x.quote,x.price,x.price]
        else:
            b[0]+=x.qty;b[1]+=x.quote;b[2]+=1;b[3]=max(b[3],x.quote);b[4]=min(b[4],x.price);b[5]=max(b[5],x.price)
        key=(x.symbol,x.time_ms//MIN*MIN,seg['id'])
        m=self.minutes.get(key)
        buy=x.quote if x.side=='BUY' else 0.;sell=x.quote if x.side=='SELL' else 0.
        if m is None:self.minutes[key]=[buy,sell,1,x.price,x.price,x.time_ms,x.aid,x.price,x.time_ms,x.aid,x.price]
        else:
            m[0]+=buy;m[1]+=sell;m[2]+=1;m[3]=min(m[3],x.price);m[4]=max(m[4],x.price)
            if (x.time_ms,x.aid)<(m[5],m[6]):m[5:8]=[x.time_ms,x.aid,x.price]
            if (x.time_ms,x.aid)>(m[8],m[9]):m[8:11]=[x.time_ms,x.aid,x.price]
        self.counters['accepted']+=1
        return True

    def flush(self):
        if not (self.buffer or self.minutes or self.seg_dirty or self.changed):return
        # Single transaction: dedup watermark and aggregates commit together.
        with self.db:
            self.db.executemany("""INSERT INTO bubbles VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(symbol,bucket_ms,segment,side,price_bin) DO UPDATE SET
                base=base+excluded.base,quote=quote+excluded.quote,n=n+excluded.n,
                max_agg_quote=max(max_agg_quote,excluded.max_agg_quote),low=min(low,excluded.low),high=max(high,excluded.high)""",
                [(*k,*v) for k,v in self.buffer.items()])
            self.db.executemany("""INSERT INTO minute VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(symbol,minute_ms,segment) DO UPDATE SET
                buy=buy+excluded.buy,sell=sell+excluded.sell,n=n+excluded.n,low=min(low,excluded.low),high=max(high,excluded.high),
                open=CASE WHEN (excluded.first_ms,excluded.first_id)<(first_ms,first_id) THEN excluded.open ELSE open END,
                first_id=CASE WHEN (excluded.first_ms,excluded.first_id)<(first_ms,first_id) THEN excluded.first_id ELSE first_id END,
                first_ms=min(first_ms,excluded.first_ms),
                close=CASE WHEN (excluded.last_ms,excluded.last_id)>(last_ms,last_id) THEN excluded.close ELSE close END,
                last_id=CASE WHEN (excluded.last_ms,excluded.last_id)>(last_ms,last_id) THEN excluded.last_id ELSE last_id END,
                last_ms=max(last_ms,excluded.last_ms)""",
                [(*k,*v) for k,v in self.minutes.items()])
            self.db.executemany("""INSERT INTO segments VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  end_ms=excluded.end_ms,n=excluded.n,end_reason=excluded.end_reason""",
                 [(g['id'],g['symbol'],g['start_ms'],g['end_ms'],g['n'],g['start_reason'],g['end_reason']) for g in self.seg_dirty.values()])
            self.db.executemany("""INSERT INTO watermarks VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET aid=excluded.aid,t=excluded.t""",
                 [(s,*self.water[s]) for s in self.changed])
        self.buffer.clear();self.minutes.clear();self.seg_dirty.clear();self.changed.clear()

    def link_events(self,snap,now,retention):
        if not isinstance(snap,dict):return
        rows=[]
        for e in snap.get('events',[]):
            try:
                t=e['observed_ms'];s=e['symbol']
                if now-retention<=t<=now+5000 and valid_symbol(s):
                    p=e.get('payload',{});ctx={k:p.get(k) for k in ('zone_id','low','high','state','focus_id','focus','structure_ms','compression_2h')}
                    rows.append((str(e['id']),s,str(e['kind']),int(t),json.dumps(ctx,ensure_ascii=False,allow_nan=False)))
            except (KeyError,TypeError,ValueError):continue
        if rows:
            with self.db:self.db.executemany('INSERT OR IGNORE INTO radar_events VALUES(?,?,?,?,?)',rows)

    def logical_bytes(self):
        pages=self.db.execute('PRAGMA page_count').fetchone()[0]
        free=self.db.execute('PRAGMA freelist_count').fetchone()[0]
        sz=self.db.execute('PRAGMA page_size').fetchone()[0]
        return (pages-free)*sz

    def prune(self,now,retention,max_bytes):
        self.flush()
        cut=now-retention
        def purge(t):
            with self.db:
                self.db.execute('DELETE FROM bubbles WHERE bucket_ms<?',(t,))
                self.db.execute('DELETE FROM minute WHERE minute_ms<?',(t,))
                self.db.execute('DELETE FROM radar_events WHERE observed_ms<?',(t,))
                self.db.execute('DELETE FROM segments WHERE end_ms<? AND end_reason IS NOT NULL',(t,))
        purge(cut)
        # Logical cap. Use freelist pages before growing the file; reclaim in bounded steps.
        while self.logical_bytes()>max_bytes:
            oldest=self.db.execute('SELECT MIN(bucket_ms) FROM bubbles').fetchone()[0]
            if oldest is None:break
            purge(oldest+30*MIN)
        self.db.execute('PRAGMA wal_checkpoint(PASSIVE)')
        self.db.execute('PRAGMA incremental_vacuum(256)')
        return self.logical_bytes()

    def coverage(self,s):
        seg=self.open.get(s)
        last=self.water.get(s)
        return dict(last_trade_ms=last[1] if last else None,segment_start_ms=seg['start_ms'] if seg else None,
                    segment_id=seg['id'] if seg else None,segment_messages=seg['n'] if seg else 0)

    def storage_range(self):
        a=self.db.execute('SELECT bucket_ms FROM bubbles ORDER BY bucket_ms LIMIT 1').fetchone()
        b=self.db.execute('SELECT bucket_ms FROM bubbles ORDER BY bucket_ms DESC LIMIT 1').fetchone()
        return a[0] if a else None,b[0] if b else None


class Collector:
    def __init__(self,a):
        self.a=a;self.out=Path(a.out);self.out.mkdir(parents=True,exist_ok=True)
        self.lock=open(self.out/'worker.lock','a');fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.store=Store(self.out/'aggflow.sqlite3')
        self.watcher=Watchlist(a.pins,a.max_symbols,a.distance)
        self.desired=[];self.why={};self.near={};self.fresh=False
        self.active=set();self.pending=None;self.seq=0;self.last_control=0.
        self.last_error=None;self.connected=False;self.started=now_ms()
        self.last_plan=0.;self.last_publish=0.;self.last_flush=0.;self.last_prune=0.
        self.storage=self.store.logical_bytes();self.last_snapshot=None

    def plan(self):
        now=now_ms();snap=readj(Path(self.a.radar)/'snapshot.json')
        self.desired,self.why,self.near,self.fresh=self.watcher.choose(snap,now,readj(self.out/'watch_request.json'))
        self.store.link_events(snap,now,self.a.retention_hours*60*MIN)

    def publish(self):
        now=now_ms()
        old,new=self.store.storage_range()
        status=[]
        for s in self.desired:
            r=self.near.get(s,(None,{}))[1]
            cv=self.store.coverage(s);last=cv['last_trade_ms']
            label=('RECIBIENDO' if self.connected and s in self.active and cv['segment_id'] and last is not None and -5000<=now-last<=60000
                   else 'SUSCRITO_SIN_MUESTRAS' if self.connected and s in self.active else 'PENDIENTE')
            status.append(dict(symbol=s,reason=self.why.get(s),status=label,distance_pct=r.get('distance_pct'),radar_state=r.get('state'),**cv))
        writej(self.out/'snapshot.json',dict(version=VERSION,created_ms=now,started_ms=self.started,
                exchange='BINANCE_USDM',connected=self.connected,radar_fresh=self.fresh,error=self.last_error,
                max_symbols=self.a.max_symbols,retention_hours=self.a.retention_hours,threshold_pct=self.a.distance,
                storage_bytes=self.storage,first_bucket_ms=old,last_bucket_ms=new,
                counters=self.store.counters,statuses=status,active_count=len(self.active)))

    def disk_ok(self):
        return shutil.disk_usage(self.out).free>=self.a.min_free_gib*1024**3

    async def control(self,ws):
        t=time.monotonic()
        if self.pending:
            if t-self.pending[3]>15:raise TimeoutError('Subscription acknowledgement timeout')
            return
        if t-self.last_control<1:return
        wanted=set(self.desired)
        remove=self.active-wanted;add=wanted-self.active
        if not remove and not add:return
        action='UNSUBSCRIBE' if remove else 'SUBSCRIBE'
        targets=remove if remove else add
        self.seq+=1;self.pending=(self.seq,action,targets,t);self.last_control=t
        await ws.send(json.dumps(dict(method=action,params=[s.lower()+'@aggTrade' for s in sorted(targets)],id=self.seq),ensure_ascii=False))

    def handle(self,raw):
        if not isinstance(raw,dict):return
        if self.pending and raw.get('id')==self.pending[0]:
            _,action,targets,_=self.pending
            if 'code' in raw or 'result' not in raw or raw['result'] is not None:
                raise RuntimeError('Subscription rejected: '+str(raw)[:250])
            if action=='SUBSCRIBE':self.active.update(targets)
            else:
                self.active.difference_update(targets)
                for s in targets:self.store.close_symbol(s,'DESELECTED')
            self.pending=None;return
        x=parse_trade(raw)
        if x and x.symbol in self.active:self.store.add(x,now_ms())
        elif isinstance(raw.get('data',raw),dict) and raw.get('data',raw).get('e')=='aggTrade' and x is None:
            self.store.counters['invalid']+=1

    async def session(self,websockets):
        self.active.clear();self.pending=None
        async with websockets.connect(WS,open_timeout=15,close_timeout=5,ping_interval=30,ping_timeout=20,
                                      max_queue=1024,max_size=2**20) as ws:
            self.connected=True;self.last_error=None
            print('LUX V1.2 CONNECTED',WS,flush=True)
            while True:
                t=time.monotonic()
                if t-self.last_plan>=15:
                    self.plan();self.last_plan=t
                await self.control(ws)
                if t-self.last_flush>=1 or len(self.store.buffer)>=10000:
                    self.store.flush();self.last_flush=t
                if t-self.last_prune>=60:
                    if not self.disk_ok():raise RuntimeError('Insufficient free disk; capture paused')
                    self.storage=self.store.prune(now_ms(),self.a.retention_hours*60*MIN,self.a.max_db_mib*1024**2);self.last_prune=t
                if t-self.last_publish>=5:
                    self.store.flush();self.publish();self.last_publish=t
                try:raw=await asyncio.wait_for(ws.recv(),timeout=.25)
                except asyncio.TimeoutError:continue
                self.handle(json.loads(raw))

    async def run(self,websockets):
        delay=5
        try:
            while True:
                start=time.monotonic()
                try:
                    self.plan()
                    if not self.disk_ok():raise RuntimeError('Insufficient free disk; capture paused')
                    await self.session(websockets)
                except (Exception,) as e:
                    self.last_error=str(e)[:300]
                    print('LUX V1.2 DISCONNECTED',self.last_error,flush=True)
                finally:
                    self.connected=False;self.active.clear();self.pending=None
                    self.store.close_all('DESCONECTADO')
                    self.publish()
                if time.monotonic()-start>120:delay=5
                await asyncio.sleep(delay);delay=min(120,delay*2)
        finally:
            self.store.close_all('DETENIDO')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--radar',default=str(RADAR));p.add_argument('--out',default=str(OUT))
    p.add_argument('--max-symbols',type=int,default=12);p.add_argument('--pins',default='BTCUSDT,ETHUSDT')
    p.add_argument('--distance',type=float,default=1.0);p.add_argument('--retention-hours',type=int,default=6)
    p.add_argument('--max-db-mib',type=int,default=768);p.add_argument('--min-free-gib',type=float,default=2.)
    a=p.parse_args();a.pins=[s.strip().upper() for s in a.pins.split(',') if s.strip()]
    if not 1<=a.max_symbols<=50 or len(set(a.pins))>=a.max_symbols or not all(valid_symbol(s) for s in a.pins):p.error('Invalid pins or max-symbols (leave one free slot)')
    if not .1<=a.distance<=3 or not 1<=a.retention_hours<=48 or a.max_db_mib<64 or a.min_free_gib<.25:p.error('Invalid distance, retention or disk limit')
    if Path(a.out).resolve()==Path(a.radar).resolve():p.error('Use separate output directory')
    try:import websockets
    except ImportError:raise SystemExit('Missing dependency websockets in this venv. Install only if absent: python -m pip install websockets')
    r=Collector(a)
    try:asyncio.run(r.run(websockets))
    except KeyboardInterrupt:pass

if __name__=='__main__':main()

"""Independent V1.3 service; only reads V1.1 SQLite and public REST.
No Redis writes, no trading. One fast batch per 5m; 15m–4h derived from it.
"""
import argparse, json, sqlite3, time, threading, urllib.request, urllib.parse, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from contextlib import closing
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF,MIN,WEEK_ORIGIN
from engine.live.data.market_intelligence_live_v11 import boundary,clean
from engine.live.data.market_intelligence_v12 import Context
from engine.live.data.regime_intelligence_v13 import evaluate
from engine.live.data.market_flow_v13 import parse_rows,aggregate,features,summarize
from engine.live.data.market_intelligence_archive_v12 import valid_symbol

FAST=('5m','15m','30m','1h','4h')

def now_ms():return int(time.time()*1000)

def universe(path,limit=None):
    u=sorted(set(Path(path).read_text(encoding='utf-8-sig').split())|{'BTCUSDT'})
    if any(not valid_symbol(s) or not s.endswith('USDT') for s in u):raise ValueError('requires USD-M USDT universe')
    return ['BTCUSDT']+[s for s in u if s!='BTCUSDT'][:limit-1 if limit is not None else len(u)]

class Store:
    def __init__(self,path):
        Path(path).parent.mkdir(parents=True,exist_ok=True);self.db=sqlite3.connect(path,timeout=15)
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('CREATE TABLE IF NOT EXISTS flow(tf TEXT,close_ms INTEGER,observed_ms INTEGER,payload TEXT,PRIMARY KEY(tf,close_ms,observed_ms))');self.db.execute('CREATE TABLE IF NOT EXISTS regime(close_ms INTEGER PRIMARY KEY,observed_ms INTEGER,payload TEXT)');self.db.execute('CREATE TABLE IF NOT EXISTS status(id INTEGER PRIMARY KEY,payload TEXT)');self.db.execute('CREATE TABLE IF NOT EXISTS flow_assets(tf TEXT PRIMARY KEY,close_ms INTEGER,observed_ms INTEGER,payload TEXT)');self.db.commit()
    def flow(self,tf,t,r):
        o=now_ms();r=dict(r,close_ms=t,observed_ms=o,tf=tf);assets=r.pop('assets',{});self.db.execute('INSERT OR IGNORE INTO flow VALUES(?,?,?,?)',(tf,t,o,json.dumps(clean(r),allow_nan=False,ensure_ascii=False)));self.db.execute('INSERT INTO flow_assets VALUES(?,?,?,?) ON CONFLICT(tf) DO UPDATE SET close_ms=excluded.close_ms,observed_ms=excluded.observed_ms,payload=excluded.payload WHERE excluded.close_ms>=flow_assets.close_ms',(tf,t,o,json.dumps(clean(assets),allow_nan=False,ensure_ascii=False)));self.db.commit()
    def regime(self,t,r):
        o=now_ms();self.db.execute('INSERT OR IGNORE INTO regime VALUES(?,?,?)',(t,o,json.dumps(clean(dict(r,close_ms=t,observed_ms=o)),allow_nan=False)));self.db.commit()
    def has_regime(self,t):return self.db.execute('SELECT 1 FROM regime WHERE close_ms=?',(t,)).fetchone() is not None
    def latest(self,tf,t):
        x=self.db.execute('SELECT payload FROM flow WHERE tf=? AND close_ms=? ORDER BY observed_ms DESC LIMIT 1',(tf,t)).fetchone();return json.loads(x[0]) if x else None
    def status(self,**r):self.db.execute('INSERT OR REPLACE INTO status VALUES(1,?)',(json.dumps(dict(r,heartbeat_ms=now_ms())),));self.db.commit()

class Rest:
    def __init__(self,pace=.65,max_used_weight=1200):self.pace=pace;self.max_used_weight=max_used_weight;self.lock=threading.Lock();self.next=0.;self.block=0.;self.errors=0;self.fast_pending=0
    def fetch(self,s,tf,t,limit=None):
        # No auth, no order methods. Pace shared by ALL workers in this process.
        while True:
            with self.lock:
                if time.monotonic()<self.block:return None,'backoff'
                wait=max(0,self.next-time.monotonic())
                if tf!='5m' and self.fast_pending:wait=max(wait,.2)
                elif wait==0:
                    self.next=time.monotonic()+self.pace;break
            time.sleep(min(wait,.2))
        interval={'1D':'1d','7D':'1w'}.get(tf,tf);q=urllib.parse.urlencode(dict(symbol=s,interval=interval,limit=limit or (96 if tf=='5m' else 2),endTime=t-1))
        try:
            with urllib.request.urlopen('https://fapi.binance.com/fapi/v1/klines?'+q,timeout=12) as r:
                data=json.load(r);used=r.headers.get('X-MBX-USED-WEIGHT-1M','')
            if str(used).isdigit() and int(used)>=self.max_used_weight:
                with self.lock:self.block=max(self.block,time.monotonic()+60)
            if not isinstance(data,list):raise ValueError('unexpected REST response')
            with self.lock:self.errors=0
            return parse_rows(data,TF[tf],t,WEEK_ORIGIN if tf=='7D' else 0),None
        except urllib.error.HTTPError as e:
            with self.lock:
                if e.code in (418,429,403,451):
                    retry=e.headers.get('Retry-After','');self.block=time.monotonic()+max(300,int(retry) if retry.isdigit() else 300)
            return None,f'HTTP {e.code}'
        except (OSError,ValueError,TypeError) as e:
            with self.lock:
                self.errors+=1
                if self.errors>=5:self.block=time.monotonic()+300;self.errors=0
            return None,type(e).__name__

def batch(rest,uni,source,targets,workers,min_cov,pilot):
    if source=='5m' and isinstance(rest,Rest):
        with rest.lock:rest.fast_pending+=1
    try:return _batch(rest,uni,source,targets,workers,min_cov,pilot)
    finally:
        if source=='5m' and isinstance(rest,Rest):
            with rest.lock:rest.fast_pending-=1

def _batch(rest,uni,source,targets,workers,min_cov,pilot):
    # For 5m, one request per symbol gets the minimum closed candles to form the
    # latest closed 4h even near the end of the next 4h (96 candles).
    t=max(targets.values());limit=max((t-c)//(TF[source]*MIN)+TF[tf]//TF[source] for tf,c in targets.items());parts={tf:[] for tf in targets};errors={};assets={tf:{} for tf in targets}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fs={pool.submit(rest.fetch,s,source,t,limit):s for s in uni}
        for f in as_completed(fs):
            s=fs[f]
            try:d,e=f.result()
            except Exception as e:d=None;e=repr(e)
            if d is None or d.empty:errors[s]=e or 'no closed bars';continue
            for tf,c in targets.items():
                b=d if tf==source else aggregate(d,tf,TF[source]);b=b.loc[b.index==c]
                if b.empty:continue
                parts[tf].append((s,b));a=features(b)
                if len(a):assets[tf][s]=a.iloc[0].to_dict()
    out={}
    for tf,c in targets.items():
        grid=pd.Index([c],name='close_ms');r=summarize(parts[tf],uni,grid,min_cov).iloc[0].to_dict();r.update(assets=assets[tf],errors=errors,missing_symbols=sorted(set(uni)-set(assets[tf])),pilot=pilot,source='binance_usdm_closed_klines',universe_mode='fixed current list');out[tf]=clean(r)
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--universe',required=True);p.add_argument('--mi-db',required=True);p.add_argument('--db',required=True);p.add_argument('--limit',type=int);p.add_argument('--once',action='store_true');p.add_argument('--flow-rest',action='store_true');p.add_argument('--pace',type=float,default=.65);p.add_argument('--max-used-weight',type=int,default=1200);p.add_argument('--workers',type=int,default=4);p.add_argument('--settle',type=int,default=90);p.add_argument('--poll',type=int,default=15);a=p.parse_args()
    if a.limit is not None and a.limit<1 or not 1<=a.workers<=6 or a.pace<.35 or a.settle<75 or a.poll<5 or a.max_used_weight<1:p.error('invalid limit/pace/workers/settle/poll')
    if Path(a.mi_db).resolve()==Path(a.db).resolve():p.error('use independent V1.3 database')
    if not Path(a.mi_db).is_file():p.error('V1.1 database not found')
    uni=universe(a.universe,a.limit);pilot=a.limit is not None;store=Store(a.db);rest=Rest(a.pace,a.max_used_weight);pending={};attempt={};done=set();regime_done=False
    with ThreadPoolExecutor(max_workers=3) as pool:
        while True:
            now=now_ms();cut=now-a.settle*1000
            for source,(targets,fut) in list(pending.items()):
                if not fut.done():continue
                del pending[source];done.add(source)
                try:
                    for tf,r in fut.result().items():
                        store.flow(tf,targets[tf],r);print(f'FLOW_V13 {tf} {targets[tf]} coverage={r["coverage_pct"]:.2f}% pressure={r["pressure_pct"]} errors={len(r["errors"])}',flush=True)
                except Exception as e:
                    print('FLOW_V13_ERROR',source,repr(e),flush=True)
                    if a.once:raise
            if a.flow_rest:
                for source,group in [('5m',FAST),('1D',('1D',)),('7D',('7D',))]:
                    if source in pending or (a.once and source in done):continue
                    targets={}
                    for tf in group:
                        t=boundary(cut,tf);old=store.latest(tf,t)
                        # One attempt per fast boundary, slow gaps may retry after 15m.
                        if old and old.get('coverage_pct',0)>=95 and old.get('configured_symbols')==len(uni) and bool(old.get('pilot'))==pilot:continue
                        if time.monotonic()-attempt.get((tf,t),-1e10)<(900 if source!='5m' else 300):continue
                        targets[tf]=t
                    if not targets:
                        if a.once:done.add(source)
                        continue
                    # Request only the minimum bars needed for these closed targets.
                    for tf,t in targets.items():attempt[(tf,t)]=time.monotonic()
                    pending[source]=(targets,pool.submit(batch,rest,uni,source,targets,a.workers,95,pilot))
            t=boundary(cut,'5m');attempt={k:v for k,v in attempt.items() if k[1]>=boundary(cut,k[0])}
            if not store.has_regime(t):
                try:
                    ctx=Context.live(a.mi_db,now-3600000,now);rows=ctx.rows(now)
                    # Respect this engine's settle even if V1.1 exposes a newer boundary.
                    rows={k:(v if v.get('close_ms')==boundary(cut,k) else {}) for k,v in rows.items()}
                    age=(now-ctx.status.get('heartbeat_ms',0))/1000
                    # V1.1 exact boundary, no stale fallback. Wait for the fast snapshot,
                    # but record N/D after 180s if unavailable. One observed sample per bucket.
                    if a.once or rows['5m'] or now-t>=180000:
                        if age>180 or ctx.status.get('pilot'):rows={}
                        r=evaluate(rows);r.update(pilot=pilot,source_heartbeat_age_s=age,source='observed_v11',source_observed_ms={k:v.get('observed_ms') for k,v in rows.items()});store.regime(t,r);regime_done=True;print('REGIME_V13',t,r['global']['state'],r['global']['phase'],flush=True)
                except (sqlite3.Error,OSError,ValueError,KeyError) as e:
                    print('REGIME_V13_ERROR',repr(e),flush=True)
                    if a.once:raise
            else:regime_done=True
            store.status(pilot=pilot,universe=len(uni),flow_rest=a.flow_rest,pending=list(pending),settle=a.settle,pace=a.pace,max_used_weight=a.max_used_weight)
            if a.once and regime_done and (not a.flow_rest or len(done)==3) and not pending:break
            time.sleep(1 if a.once else a.poll)

if __name__=='__main__':main()

"""Independent read-only market-data consumer; publishes its own SQLite snapshots.
UTC closed candles only. No orders, no changes to upstream Redis.
"""
import argparse
import json
import math
import sqlite3
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF, MIN, WEEK_ORIGIN, primitives, collective, aggregate, label

N = 72  # 42 prior bars + recent chart history
FIELDS = ['open','high','low','close','volume','quote_volume']

def boundary(now, tf):
    step=TF[tf]*MIN; o=WEEK_ORIGIN if tf=='7D' else 0
    return (int(now)-o)//step*step+o

def parse_candles(raw, tf, cutoff):
    step=TF[tf]*MIN; o=WEEK_ORIGIN if tf=='7D' else 0
    rows={}; conflicts=set()
    for item in raw:
        try:
            x=json.loads(item) if isinstance(item,(str,bytes)) else item
            t=int(x['timestamp'])+step
            if t>cutoff or (t-o)%step: continue
            if x.get('close_timestamp') is not None and int(x['close_timestamp']) not in (t-1,t): continue
            if x.get('is_closed') is False or x.get('closed') is False: continue
            p=[float(x[k]) for k in FIELDS[:5]]
            q=x.get('quoteVolume') or x.get('quote_volume') or x.get('quote_asset_volume')
            p.append(float(q) if q is not None else p[4]*p[3])
            if not all(math.isfinite(v) for v in p) or min(p[:4])<=0 or min(p[4:])<0 or p[1]<max(p[:4]) or p[2]>min(p[:4]): continue
            if t in rows and rows[t]!=p: conflicts.add(t)
            rows[t]=p
        except (KeyError,ValueError,TypeError,OverflowError): continue
    for t in conflicts: rows.pop(t,None)
    d=pd.DataFrame.from_dict(rows,orient='index',columns=FIELDS).sort_index()
    d.index.name='close_ms'; return d

def ready(b, tf, t):
    step=TF[tf]*MIN
    return all(x in b.index for x in range(t-42*step,t+1,step))

def clean(v):
    if isinstance(v,dict): return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)): return [clean(x) for x in v]
    if isinstance(v,np.generic): v=v.item()
    if isinstance(v,float) and not math.isfinite(v): return None
    return v

def rolling_btc(b, t):
    # Hourly endpoints, explicitly timestamped, no open hourly candle.
    h=boundary(t,'1h'); out={'btc_rolling_close_ms':h}
    for key,n in [('1h',1),('4h',4),('24h',24),('7d',168)]:
        grid=np.arange(h-n*3600000,h+1,3600000)
        if all(x in b.index for x in grid): out['btc_return_'+key]=100*(b.loc[h,'close']/b.loc[grid[0],'close']-1)
        else: out['btc_return_'+key]=None
    return out

def snapshot(parts, btc, btc_hour, universe, tf, t, sources, min_coverage=95):
    p={s:primitives(b,tf) for s,b in parts.items() if not b.empty}
    co=collective(p,universe,min_coverage) if p else pd.DataFrame()
    bp=primitives(btc,tf) if not btc.empty else pd.DataFrame()
    result={'tf':tf,'close_ms':t,'configured_symbols':len(universe),'valid_symbols':0,'coverage_pct':0.,'source_counts':sources}
    if t in co.index: result.update(co.loc[t].to_dict())
    if t in bp.index: result.update(bp.loc[t].to_dict())
    # Return independent of the volume baseline for BTC Regime.
    step=TF[tf]*MIN
    if t in btc.index and t-step in btc.index:
        result['return_pct']=100*(btc.loc[t,'close']/btc.loc[t-step,'close']-1)
        result['btc_price']=btc.loc[t,'close']
    # Independent directional breadth (2 consecutive closes), explicitly separate
    # from original Market Flow's 43-bar eligible-universe breadth.
    rr={s:float(100*(b.loc[t,'close']/b.loc[t-step,'close']-1)) for s,b in parts.items() if t in b.index and t-step in b.index}
    rn=len(rr); rc=100*rn/len(universe)
    result['directional_valid_symbols']=rn;result['directional_coverage_pct']=rc
    if rc>=min_coverage and rn:
        result.update(directional_breadth=100*sum(v>0 for v in rr.values())/rn,directional_positive=sum(v>0 for v in rr.values()),directional_negative=sum(v<0 for v in rr.values()),directional_flat=sum(v==0 for v in rr.values()))
    result.update(rolling_btc(btc_hour,t))
    result['global_regime']=label({k:(np.nan if v is None else v) for k,v in result.items()})
    series=pd.DataFrame(index=pd.Index(np.arange(t-23*step,t+1,step),name='close_ms'))
    if not btc.empty: series=series.join(btc[['close']].rename(columns={'close':'btc_price'}))
    if not co.empty: series=series.join(co[['breadth','median_relative_volume','negative_high_volume_pct']])
    result['series']=[{'close_ms':int(i),**r.to_dict()} for i,r in series.iterrows()]
    return clean(result)

class Store:
    def __init__(self,path):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path,timeout=10)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS snapshots(tf TEXT, close_ms INTEGER, observed_ms INTEGER, payload TEXT, PRIMARY KEY(tf,close_ms,observed_ms))')
        self.db.execute('CREATE TABLE IF NOT EXISTS status(id INTEGER PRIMARY KEY, payload TEXT)');self.db.commit()
    def save(self,s):
        obs=int(time.time()*1000); s=dict(s,observed_ms=obs)
        self.db.execute('INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?)',(s['tf'],s['close_ms'],obs,json.dumps(s,allow_nan=False)));self.db.commit()
    def latest(self,tf,t):
        r=self.db.execute('SELECT payload FROM snapshots WHERE tf=? AND close_ms=? ORDER BY observed_ms DESC LIMIT 1',(tf,t)).fetchone()
        return json.loads(r[0]) if r else None
    def status(self,**kw):
        self.db.execute('INSERT OR REPLACE INTO status VALUES(1,?)',(json.dumps(dict(kw,heartbeat_ms=int(time.time()*1000))),));self.db.commit()

class Rest:
    def __init__(self,enabled=False,delay=.35): self.enabled=enabled;self.delay=delay;self.block_until=0;self.cache={};self.lock=threading.Lock();self.next_request=0.;self.failures=0
    def fetch(self,s,tf,t,n=N):
        key=(s,tf,t,n)
        with self.lock:
            if key in self.cache: return self.cache[key]
            if not self.enabled or time.time()<self.block_until: return parse_candles([],tf,t)
        interval={'1D':'1d','7D':'1w'}.get(tf,tf)
        q=urllib.parse.urlencode(dict(symbol=s,interval=interval,limit=n,endTime=t-1))
        try:
            with self.lock:
                if time.time()<self.block_until: return parse_candles([],tf,t)
                time.sleep(max(0,self.next_request-time.monotonic()));self.next_request=time.monotonic()+self.delay
            with urllib.request.urlopen('https://fapi.binance.com/fapi/v1/klines?'+q,timeout=12) as r: data=json.load(r)
            raw=[dict(timestamp=x[0],open=x[1],high=x[2],low=x[3],close=x[4],volume=x[5],close_timestamp=x[6],quoteVolume=x[7]) for x in data]
            b=parse_candles(raw,tf,t)
            with self.lock:
                self.failures=0
                # Empty exchange results are not retried for the same boundary.
                self.cache[key]=b
            return b
        except urllib.error.HTTPError as e:
            with self.lock:
                if e.code in (418,429,403,451): self.block_until=time.time()+max(300,int(e.headers.get('Retry-After','300')) if str(e.headers.get('Retry-After','')).isdigit() else 300)
                elif e.code==400: self.cache[key]=parse_candles([],tf,t)
                else:
                    self.failures+=1
                    if self.failures>=3:self.block_until=time.time()+300;self.failures=0
            return parse_candles([],tf,t)
        except (OSError,ValueError,TypeError,IndexError):
            with self.lock:
                self.failures+=1
                if self.failures>=3:self.block_until=time.time()+300;self.failures=0
            return parse_candles([],tf,t)
    def prune(self,now):
        with self.lock: self.cache={k:v for k,v in self.cache.items() if k[2]>=boundary(now,k[1])}

def histories(redis, symbols, tf, t, count=N):
    out={};symbols=list(symbols)
    for start in range(0,len(symbols),40):
        chunk=symbols[start:start+40];p=redis.pipeline(transaction=False)
        for s in chunk:p.lrange(f'market-data:v1:history:{s}:{tf.lower()}',-count,-1)
        out.update({s:parse_candles(raw,tf,t) for s,raw in zip(chunk,p.execute())})
    return out

def run_frame(redis,rest,universe,tf,t,min_cov):
    parts=histories(redis,universe,tf,t); counts={'redis_native':0,'redis_aggregated':0,'binance_rest':0,'insufficient':0}
    # Prefer native data; 5m->15/30m, 15m->1h, 1h->4h, 4h->1D.
    lower={'15m':'5m','30m':'5m','1h':'15m','4h':'1h','1D':'4h','7D':'1D'}.get(tf)
    missing=[s for s,b in parts.items() if not ready(b,tf,t)]
    if lower and missing:
        for s,b in histories(redis,missing,lower,t,count=400).items():
            if b.empty: continue
            agg=aggregate(b.reset_index(),tf,TF[lower]);
            if ready(agg,tf,t): parts[s]=agg; counts['redis_aggregated']+=1
    counts['redis_native']=sum(ready(b,tf,t) for b in parts.values())-counts['redis_aggregated']
    for s,b in parts.items():
        if ready(b,tf,t): continue
        other=rest.fetch(s,tf,t)
        if ready(other,tf,t): parts[s]=other;counts['binance_rest']+=1
        else:
            counts['insufficient']+=1
            if not other.empty and (len(other)>len(b) or b.empty or other.index.max()>b.index.max()): parts[s]=other
    btc=parts['BTCUSDT'];hour=histories(redis,['BTCUSDT'],'1h',boundary(t,'1h'),200)['BTCUSDT']
    if len(hour)<169 or boundary(t,'1h') not in hour.index:
        other=rest.fetch('BTCUSDT','1h',boundary(t,'1h'),200)
        if len(other)>len(hour): hour=other
    return snapshot(parts,btc,hour,universe,tf,t,counts,min_cov)

def main():
    a=argparse.ArgumentParser();a.add_argument('--universe',required=True);a.add_argument('--db',required=True);a.add_argument('--redis-host',default='127.0.0.1');a.add_argument('--redis-port',type=int,default=6379);a.add_argument('--redis-db',type=int,default=0);a.add_argument('--rest-fallback',action='store_true');a.add_argument('--poll',type=int,default=30);a.add_argument('--settle',type=int,default=75);a.add_argument('--retry',type=int,default=300);a.add_argument('--min-coverage',type=float,default=95);a.add_argument('--limit',type=int);a.add_argument('--once',action='store_true');args=a.parse_args()
    import redis
    uni=sorted(set(Path(args.universe).read_text().split())|{'BTCUSDT'})
    if args.limit: uni=['BTCUSDT']+[s for s in uni if s!='BTCUSDT'][:max(0,args.limit-1)]
    r=redis.Redis(host=args.redis_host,port=args.redis_port,db=args.redis_db,socket_timeout=15,decode_responses=True)
    if not (0<args.min_coverage<=100 and args.settle>=0 and args.retry>=30):a.error('invalid coverage/settle/retry')
    store=Store(args.db);rest=Rest(args.rest_fallback);attempts={};pending={};submitted=set()
    # Slow daily/weekly warmup cannot block the fast timeframes.
    with ThreadPoolExecutor(max_workers=3) as fast, ThreadPoolExecutor(max_workers=2) as slow:
        while True:
            now=int(time.time()*1000)-args.settle*1000;rest.prune(now)
            for tf,(key,fut) in list(pending.items()):
                if not fut.done():continue
                del pending[tf];attempts[key]=time.monotonic()
                try:
                    s=fut.result();s['pilot']=bool(args.limit);store.save(s)
                    print(f"MI_LIVE {tf} {key[1]} coverage={s['coverage_pct']:.2f}% sources={s['source_counts']}",flush=True)
                except Exception as e:
                    print('MI_LIVE_ERROR',tf,repr(e),flush=True)
                    if args.once:raise
            for tf in TF:
                if tf in pending or (args.once and tf in submitted):continue
                t=boundary(now,tf);key=(tf,t);old=store.latest(tf,t)
                if old and old.get('coverage_pct',0)>=args.min_coverage and old.get('btc_return_7d') is not None and old.get('configured_symbols')==len(uni) and bool(old.get('pilot'))==bool(args.limit):submitted.add(tf);continue
                if time.monotonic()-attempts.get(key,-1e9)<args.retry:continue
                pending[tf]=(key,(slow if tf in ('1D','7D') else fast).submit(run_frame,r,rest,uni,tf,t,args.min_coverage));submitted.add(tf)
            attempts={k:v for k,v in attempts.items() if k[1]>=boundary(now,k[0])}
            store.status(state='calculating' if pending else 'idle',active_frames=list(pending),universe=len(uni),pilot=bool(args.limit),settle=args.settle,rest_fallback=args.rest_fallback)
            if args.once and len(submitted)==len(TF) and not pending:break
            time.sleep(1 if args.once else max(5,args.poll))

if __name__=='__main__':main()

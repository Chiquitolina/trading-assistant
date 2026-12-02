"""Read-only Redis shadow observer, local SQLite output. Never submits orders."""
import argparse,fcntl,json,logging,os,sqlite3,time
from pathlib import Path
from engine.live.data.rsi_extreme_short_v1 import Bar,Detector,STEP
from engine.live.data.rsi_market_core import normalized_bar
from engine.live.data.redis_market_data_protocol import STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY,last_closed_key

HEALTH='rsi-market:v343:health'
LOG=logging.getLogger('extreme-short-shadow')
MAX_AGE=20_000

def decode(raw):
    try: x=json.loads(raw); return x if isinstance(x,dict) else {}
    except (TypeError,ValueError): return {}

def gate(values,now):
    health,status=map(decode,values[:2]); heartbeat,replay=values[2:]
    identity=tuple(health.get(k) for k in ('run_id','source_id','early_epoch'))
    try:
        if replay or not heartbeat or not all(isinstance(x,str) and x for x in identity) or health['phase']!='RUNNING' or not health['symbol_early'] or not 0<=now-health['updated_ms']<=15000 or status['phase']!='READY' or not status['running'] or status['service_id']!=identity[1]: return None
    except (KeyError,TypeError): return None
    return identity

def candidate(raw,marker,symbol,identity,target,now):
    x=decode(raw)
    try:
        if tuple(x[k] for k in ('run_id','source_id','early_epoch'))!=identity or x['tf']!='1m' or x['symbol']!=symbol or x['close_ms']!=target or not 0<=now-target<=MAX_AGE or not target<=x['updated_ms']<=now or x['bootstrap'] or x['readiness_mode']!='MARKER': return None
        bar=normalized_bar(marker,symbol,'1m'); row=x['row']
        if bar is None or bar['timestamp']+STEP!=target or row['symbol']!=symbol or row['price']!=bar['close'] or row['bars']<400: return None
        b=Bar(target,bar['open'],bar['high'],bar['low'],bar['close'],float(row['rsi_6']))
        return (b,x['updated_ms']) if b.valid() else None
    except (KeyError,TypeError,ValueError): return None

def main():
    import redis
    p=argparse.ArgumentParser(); p.add_argument('--symbols',default='refs/v2_oct_20261011/oct_dashboard_symbols_290.txt'); p.add_argument('--output',default='reports/rsi_extreme_short_v1/shadow.sqlite3'); args=p.parse_args()
    syms=sorted(x.strip().upper() for x in Path(args.symbols).read_text().splitlines() if x.strip())
    if not syms or len(set(syms))!=len(syms): raise ValueError('Invalid symbols')
    path=Path(args.output); path.parent.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    with open(str(path)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db=sqlite3.connect(path); db.execute('PRAGMA journal_mode=WAL'); db.execute('CREATE TABLE IF NOT EXISTS signals(symbol TEXT,kind TEXT,close_ms INTEGER,episode_ms INTEGER,observed_ms INTEGER,payload TEXT,PRIMARY KEY(symbol,kind,close_ms))'); db.execute('CREATE TABLE IF NOT EXISTS coverage(close_ms INTEGER PRIMARY KEY,accepted INTEGER,expected INTEGER,reason TEXT)'); db.commit()
        client=redis.Redis(host=os.getenv('REDIS_HOST','127.0.0.1'),port=int(os.getenv('REDIS_PORT','6379')),db=int(os.getenv('REDIS_DB','0')),decode_responses=True,socket_timeout=3,socket_connect_timeout=3)
        keys=[HEALTH,STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY]; detectors={s:Detector() for s in syms}; target=None; done=set(); identity=None; reason='STARTING'
        def reset():
            for d in detectors.values(): d.reset()
        while True:
            try:
                now=time.time_ns()//1_000_000; t=now//STEP*STEP
                if target!=t:
                    if target is not None:
                        with db: db.execute('INSERT OR IGNORE INTO coverage VALUES(?,?,?,?)',(target,len(done),len(syms),reason))
                        LOG.info('close=%s coverage=%s/%s reason=%s',target,len(done),len(syms),reason)
                    target=t; done=set(); reason='NO_SNAPSHOT'
                if now-t>MAX_AGE or len(done)==len(syms): time.sleep(.8); continue
                current=gate(client.mget(keys),now)
                if current is None: reset(); identity=None; reason='GATE_BLOCKED'; time.sleep(1); continue
                if current!=identity: reset(); identity=current
                remaining=[s for s in syms if s not in done]
                for n in range(0,len(remaining),32):
                    batch=remaining[n:n+32]; values=client.mget([f'rsi-market:v343:symbol:1m:{s}' for s in batch]); marks=client.mget([last_closed_key(s,'1m') for s in batch]); observed=time.time_ns()//1_000_000
                    if gate(client.mget(keys),time.time_ns()//1_000_000)!=identity: reset(); identity=None; reason='GATE_CHANGED'; break
                    with db:
                        for s,raw,marker in zip(batch,values,marks):
                            hit=candidate(raw,marker,s,identity,t,observed)
                            if not hit: continue
                            bar,published=hit
                            for e in detectors[s].step(bar):
                                payload=dict(e,symbol=s,published_ms=published,observed_ms=observed,run_id=identity[0],source_id=identity[1],early_epoch=identity[2],mode='SHADOW_NO_ORDERS')
                                db.execute('INSERT OR IGNORE INTO signals VALUES(?,?,?,?,?,?)',(s,e['kind'],t,e['episode_ms'],observed,json.dumps(payload,allow_nan=False)))
                                LOG.info('signal=%s symbol=%s rsi=%.4f lag_ms=%s',e['kind'],s,bar.rsi,observed-t)
                            done.add(s)
                    if done: reason='OBSERVED'
                time.sleep(1)
            except redis.RedisError as exc:
                reset(); identity=None; reason='REDIS_ERROR'; LOG.warning('Redis unavailable: %s',type(exc).__name__); time.sleep(3)

if __name__=='__main__': main()

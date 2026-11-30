"""Independent read-only market-data consumer; writes only rsi-market:v1 and rsi-market:v3:exhaustion keys.
Polling canonical history at closed boundaries avoids stream cursor loss on restart.
"""
import argparse
import gzip
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

from engine.live.data.redis_market_data_protocol import history_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from engine.live.data.rsi_market_core import TF_MS, PREFIX, PERIODS, boundary, closed_suffix, summarize, snapshot_key, metrics

from engine.live.data.rsi_market_exhaustion import scan_bars, build_snapshot, exhaustion_key
from engine.live.data.rsi_market_registry import Registry, registry_status_key, GIB, registry_path
from engine.live.data.rsi_market_lifecycle import Lifecycle, status_key as post_status_key

from engine.live.data.rsi_market_post_rsi import PostRSI, status_key as post_rsi_status_key
from engine.live.data.rsi_market_structures import StructuralRegistry, status_key as structure_status_key

ROOT=Path(__file__).resolve().parents[3]
UNIVERSE=ROOT/'refs/v2_oct_20261011/oct_dashboard_symbols_290.txt'
LOG=logging.getLogger('rsi-market')


def load_symbols(path):
    items=[x.strip().upper() for x in Path(path).read_text().splitlines() if x.strip()]
    if not items or len(set(items))!=len(items): raise ValueError('Empty or duplicate symbol universe')
    return items


class Archive:
    def __init__(self,path,days):
        path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS snapshots(tf TEXT, close_ms INTEGER, payload BLOB, PRIMARY KEY(tf,close_ms))')
        self.days=days
        self.last_prune=0
    def save(self,snapshot):
        packed=gzip.compress(json.dumps(snapshot,allow_nan=False,separators=(',',':')).encode(),compresslevel=3)
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?,?)',(snapshot['tf'],snapshot['close_ms'],packed))
            now=int(time.time()*1000)
            if now-self.last_prune>3600000:
                self.db.execute('DELETE FROM snapshots WHERE close_ms<?',(now-self.days*86400000,)); self.last_prune=now


class Worker:
    def __init__(self,client,symbols,archive=None,settle=8,retry=20,exhaustion=False,registry=None,lifecycle=None,post_rsi=None,structures=None):
        self.client=client; self.symbols=symbols; self.archive=archive
        self.exhaustion=exhaustion; self.registry=registry; self.lifecycle=lifecycle; self.post_rsi=post_rsi; self.structures=structures
        self.settle=settle; self.retry=retry; self.state={}; self.source_id=None
        self.post_ready={}; self.post_pending={}; self.backlog_last=None; self.backlog_cursor=0
    def status(self,phase,**kwargs):
        self.client.set(f'{PREFIX}:status',json.dumps(dict(phase=phase,updated_ms=int(time.time()*1000),**kwargs)),ex=45)
    def tick(self,now_ms):
        status_raw,heartbeat,replay=self.client.mget([STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY])
        if replay:
            self.status('REPLAY_BLOCKED'); return
        status=json.loads(status_raw) if status_raw else {}
        if not heartbeat or status.get('phase')!='READY' or not status.get('running'):
            self.status('WAITING_FOR_PRODUCER',producer_phase=status.get('phase')); return
        active=[t for t in TF_MS if t in [str(x).lower() for x in status.get('timeframes',[])]]
        source_id=status.get('service_id')
        if source_id!=self.source_id:
            self.state.clear(); self.source_id=source_id
            self.post_ready.clear(); self.post_pending.clear(); self.backlog_last=None; self.backlog_cursor=0
        self.status('RUNNING',active_tfs=active,expected_symbols=len(self.symbols),producer_symbols=status.get('symbols'),source_id=source_id,exhaustion_enabled=self.exhaustion,registry_enabled=self.exhaustion and self.registry is not None,post_enabled=self.lifecycle is not None,post_rsi_enabled=self.post_rsi is not None,post_rsi_backlog_enabled=self.post_rsi is not None and self.lifecycle is not None,structures_enabled=self.structures is not None)
        for tf in sorted(active,key=lambda t: TF_MS[t],reverse=True):
            target=boundary(now_ms,tf,self.settle*1000)
            state=self.state.get(tf)
            if state and state['target']==target:
                if state.get('published') and (all(s in state['rows'] and state['rows'][s]['bars']>max(PERIODS) for s in self.symbols) or now_ms-state['attempt']<self.retry*1000): continue
            else:
                state={'target':target,'rows':{},'attempt':0,'scans':{}}; self.state[tf]=state
            pending=[s for s in self.symbols if s not in state['rows'] or state['rows'][s]['bars']<=max(PERIODS)]
            post_bars={}
            for start in range(0,len(pending),32):
                group=pending[start:start+32]
                pipe=self.client.pipeline(transaction=False)
                for s in group: pipe.lrange(history_key(s,tf),0,-1)
                for s,raw in zip(group,pipe.execute()):
                    bars=closed_suffix(raw,s,tf,target)
                    if (self.lifecycle is not None or self.structures is not None) and bars: post_bars[s]=bars
                    row=summarize(s,tf,bars)
                    if row is not None: state['rows'][s]=row
                    if self.exhaustion and bars:
                        try:
                            state['scans'][s]=scan_bars(s,tf,bars,with_evidence=self.registry is not None)
                        except Exception:
                            state['scans'].pop(s,None)
                            LOG.exception('Exhaustion scan failed for %s %s',s,tf)
            state['attempt']=now_ms
            rows=[state['rows'][s] for s in self.symbols if s in state['rows']]
            snapshot=dict(version=1,tf=tf,close_ms=target,generated_ms=int(time.time()*1000),source_id=source_id,
                          expected=len(self.symbols),received=len(rows),missing=[s for s in self.symbols if s not in state['rows']],
                          rows=rows,metrics={str(p):metrics(rows,p) for p in PERIODS})
            if self.archive: self.archive.save(snapshot)
            self.client.set(snapshot_key(tf),json.dumps(snapshot,allow_nan=False,separators=(',',':')))
            if self.exhaustion:
                try:
                    exhaustion=build_snapshot(tf,target,source_id,len(self.symbols),state['scans'],int(time.time()*1000))
                    if self.registry is not None:
                        try:
                            inserted=self.registry.save(exhaustion,state['scans'],snapshot)
                            info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),inserted=inserted,candidates=len(exhaustion['events']))
                            LOG.info('Registry %s close=%s inserted=%s',tf,target,inserted)
                        except Exception as exc:
                            info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc))
                            LOG.exception('Registry save failed for %s; live scanner continues',tf)
                        self.client.set(registry_status_key(tf),json.dumps(info))
                    self.client.set(exhaustion_key(tf),json.dumps(exhaustion,allow_nan=False,separators=(',',':')))
                    LOG.info('Exhaustion %s eligible=%s candidates=%s',tf,exhaustion['eligible'],len(exhaustion['events']))
                except Exception:
                    LOG.exception('Exhaustion snapshot failed for %s',tf)
            if self.lifecycle is not None:
                try:
                    result=self.lifecycle.advance(tf,target,post_bars)
                    info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),states=result)
                    LOG.info('POST %s close=%s states=%s',tf,target,result)
                except Exception as exc:
                    info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc))
                    LOG.exception('POST update failed for %s; live scanner continues',tf)
                self.client.set(post_status_key(tf),json.dumps(info))
            if self.post_rsi is not None and self.lifecycle is not None and info.get('phase')!='OK':
                self.post_ready.pop(tf,None); self.post_pending.pop(tf,None)
                self.client.set(post_rsi_status_key(tf),json.dumps(dict(phase='WAITING_FOR_POST',close_ms=target,updated_ms=int(time.time()*1000))))
            if self.post_rsi is not None and self.lifecycle is not None and info.get('phase')=='OK':
                self.post_ready[tf]=target
                self._post_batch(tf,target,backlog=False)
            if self.structures is not None:
                try:
                    result=self.structures.advance(tf,target,post_bars,source_id,int(time.time()*1000))
                    structure_info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),**result)
                    LOG.info('RSI Structures %s close=%s %s',tf,target,result)
                except Exception as exc:
                    structure_info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc))
                    LOG.exception('RSI structures failed for %s; previous layers continue',tf)
                self.client.set(structure_status_key(tf),json.dumps(structure_info))
            state['published']=True
            LOG.info('%s close=%s coverage=%s/%s',tf,target,len(rows),len(self.symbols))

        self.drain_backlog(active,now_ms)

    def _post_batch(self,tf,target,backlog):
        try:
            follow=(self.post_rsi.advance(tf,target,limit=100,budget_s=1.0)
                    if backlog else self.post_rsi.advance(tf,target))
            self.post_pending[tf]=follow['pending']
            ri=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),mode='BACKLOG' if backlog else 'CLOSE',**follow)
            LOG.info('POST RSI %s close=%s %s',tf,target,ri)
        except Exception as exc:
            self.post_pending[tf]=None  # retry, do not block the scanner
            ri=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc),mode='BACKLOG' if backlog else 'CLOSE')
            LOG.exception('POST RSI failed for %s; previous layers continue',tf)
        self.client.set(post_rsi_status_key(tf),json.dumps(ri))

    def drain_backlog(self,active,now_ms):
        # Called only after READY/live checks and live close processing. No market history reads.
        if self.post_rsi is None or self.lifecycle is None: return
        if self.backlog_last is not None and now_ms-self.backlog_last<15000: return
        order=list(TF_MS)
        for offset in range(len(order)):
            idx=(self.backlog_cursor+offset)%len(order); tf=order[idx]
            if tf not in active or tf not in self.post_ready or self.post_pending.get(tf)==0: continue
            self.backlog_last=now_ms; self.backlog_cursor=(idx+1)%len(order)
            self._post_batch(tf,self.post_ready[tf],backlog=True)
            break


def main():
    from dotenv import load_dotenv
    import redis
    load_dotenv(ROOT/'.env')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbols',default=str(UNIVERSE)); parser.add_argument('--archive',default=str(ROOT/'reports/rsi_market_v1/snapshots.sqlite3'))
    parser.add_argument('--retention-days',type=int,default=7); parser.add_argument('--no-archive',action='store_true'); parser.add_argument('--once',action='store_true')
    parser.add_argument('--no-exhaustion',action='store_true',help='Disable V3 candidate scanner; retain V1/V2')
    parser.add_argument('--no-registry',action='store_true',help='Disable V3.1 persistence only')
    parser.add_argument('--no-post-rsi',action='store_true',help='Disable V3.3.1 POST RSI tracking only')
    parser.add_argument('--no-post',action='store_true',help='Disable V3.2 POST tracking only')
    parser.add_argument('--no-structures',action='store_true',help='Disable independent V3.4 research')
    parser.add_argument('--structures-max-mib',type=int,default=512)
    parser.add_argument('--registry-min-free-gib',type=float,default=2)
    parser.add_argument('--registry-max-gib',type=float,default=2)
    args=parser.parse_args()
    if args.registry_min_free_gib<0 or args.registry_max_gib<0.001: parser.error('invalid registry storage limits')
    if args.structures_max_mib<1: parser.error('invalid structural storage limit')
    if args.retention_days<1: parser.error('retention must be >=1')
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    client=redis.Redis(host=os.getenv('REDIS_HOST','127.0.0.1'),port=int(os.getenv('REDIS_PORT','6379')),db=int(os.getenv('REDIS_DB','0')),decode_responses=True,socket_timeout=10,socket_connect_timeout=5)
    archive=None if args.no_archive else Archive(args.archive,args.retention_days)
    registry=None if args.no_registry or args.no_exhaustion else Registry(registry_path(),int(args.registry_min_free_gib*GIB),int(args.registry_max_gib*GIB))
    worker=Worker(client,load_symbols(args.symbols),archive,exhaustion=not args.no_exhaustion,registry=registry,lifecycle=None if args.no_post or registry is None else Lifecycle(registry),post_rsi=None if args.no_post or args.no_post_rsi or registry is None else PostRSI(registry),structures=None if args.no_structures else StructuralRegistry(min_free=int(args.registry_min_free_gib*GIB),max_bytes=args.structures_max_mib*1024**2))
    # A single local process is expected; Redis lease prevents accidental duplicate workers.
    lock=client.lock(f'{PREFIX}:worker-lock',timeout=180,blocking_timeout=0)
    if not lock.acquire(): raise SystemExit('RSI worker already running')
    try:
        while True:
            try:
                lock.reacquire()
                worker.tick(int(time.time()*1000))
            except Exception:
                LOG.exception('RSI worker tick failed')
                if args.once: raise
                try: worker.status('ERROR')
                except Exception: pass
                if not lock.owned(): raise SystemExit('Worker lease lost')
            if args.once: break
            time.sleep(3)
    finally:
        if lock.owned(): lock.release()

if __name__=='__main__': main()

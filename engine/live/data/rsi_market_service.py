"""V3.4.3: independent 1m symbol readiness and early publication, exact windows.
One process, one SQLite writer, independent lease/health supervision.
"""
import argparse
import gzip
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import queue
import threading
import uuid
import math
import signal
from collections import deque

from engine.live.data.redis_market_data_protocol import history_key, last_closed_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from engine.live.data.rsi_market_core import TF_MS, PREFIX, PERIODS, boundary, closed_suffix, summarize, snapshot_key, metrics, wilder, normalized_bar, wilder_bundle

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
        self.db=sqlite3.connect(path,check_same_thread=False)  # exclusive research-lane ownership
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


PERF_PREFIX='rsi-market:v341'  # preserve existing audit keys and watermarks
ADAPT_PREFIX='rsi-market:v342'
EARLY_PREFIX='rsi-market:v343'
VERSION='3.4.3'

def symbol_key(symbol):
    return f'{EARLY_PREFIX}:symbol:1m:{symbol}'

def latency_stats(samples):
    values=sorted(samples)
    if not values: return dict(n=0,p50=None,p95=None,p99=None,max=None)
    return dict(n=len(values),p50=values[math.ceil(.50*len(values))-1],p95=values[math.ceil(.95*len(values))-1],p99=values[math.ceil(.99*len(values))-1],max=values[-1])


class Worker:
    def __init__(self,client,symbols,archive=None,settle=8,retry=20,exhaustion=False,registry=None,lifecycle=None,post_rsi=None,structures=None,*,async_research=False,queue_size=8,adaptive_close=False,cache_history=True,symbol_early=False,pump_p02=False,pump_registry=None):
        self.client=client; self.symbols=symbols; self.archive=archive
        self.exhaustion=exhaustion; self.registry=registry; self.lifecycle=lifecycle; self.post_rsi=post_rsi; self.structures=structures
        self.settle=settle; self.retry=retry; self.state={}; self.source_id=None
        self.post_ready={}; self.post_pending={}; self.backlog_last=None; self.backlog_cursor=0
        self.async_research=async_research; self.jobs=queue.Queue(maxsize=queue_size)
        self.stop=threading.Event(); self.thread=None; self.run_id=uuid.uuid4().hex
        self.health_lock=threading.RLock(); self.status_payload={}; self.fast_at=time.monotonic(); self.research_at=self.fast_at
        self.fast_stage='STARTING'; self.research_stage='IDLE'; self.research_job=None; self.accepted=0; self.finished=0; self.failed=0; self.submission_seq=0
        self.backpressure_since=None; self.research_timings={}; self.research_stage_started=self.research_at
        self.adaptive_close=adaptive_close; self.cache_history=cache_history
        self.symbol_early=symbol_early and adaptive_close
        self.pump_p02=pump_p02 and self.symbol_early
        self.pump_registry=pump_registry if self.pump_p02 else None
        self.early_epoch=uuid.uuid4().hex
        self.parsed_cache={}; self.readiness={}; self.latencies=deque(maxlen=180); self.latency_target=None
        self.last_live={}; self.gap_counts={}; self.research_source=None; self.recovery_checked=set()
    def progress(self,stage):
        with self.health_lock:
            self.fast_at=time.monotonic(); self.fast_stage=stage
            if stage=='RESEARCH_BACKPRESSURE':
                if self.backpressure_since is None: self.backpressure_since=self.fast_at
            else: self.backpressure_since=None
    def research_progress(self,stage):
        with self.health_lock:
            now=time.monotonic()
            if self.research_job is not None and self.research_stage!='IDLE':
                self.research_timings[self.research_stage]=round((now-self.research_stage_started)*1000)
            self.research_at=now; self.research_stage_started=now; self.research_stage=stage
    def producer(self):
        status_raw,heartbeat,replay=self.client.mget([STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY])
        if replay: return 'REPLAY_BLOCKED',{}
        status=json.loads(status_raw) if status_raw else {}
        if not heartbeat or status.get('phase')!='READY' or not status.get('running'): return 'WAITING_FOR_PRODUCER',status
        return 'RUNNING',status
    def status(self,phase,**kwargs):
        with self.health_lock:
            self.status_payload=dict(phase=phase,**kwargs)
            self._write_health()
    def _write_health(self,producer=None):
        # Caller holds health_lock; refresh is independent of research work.
        now=time.monotonic(); ms=int(time.time()*1000)
        payload=dict(self.status_payload)
        if not payload: payload={'phase':'STARTING'}
        if producer is not None:
            phase,source=producer
            if phase!='RUNNING': payload.update(phase=phase,producer_phase=source.get('phase'))
            elif payload.get('phase')=='RUNNING' and payload.get('source_id')!=source.get('service_id'): payload['phase']='SOURCE_CHANGED'
        fast_age=round(now-self.fast_at,3); research_age=round(now-self.research_at,3)
        if payload.get('phase')=='RUNNING' and fast_age>45: payload['phase']='STALLED'
        if payload.get('phase')=='RUNNING' and self.backpressure_since is not None and now-self.backpressure_since>5: payload['phase']='BACKPRESSURE'
        health=dict(version=VERSION,run_id=self.run_id,updated_ms=ms,phase=payload['phase'],fast_stage=self.fast_stage,fast_progress_age_s=fast_age,research_stage=self.research_stage,research_progress_age_s=research_age,research_stalled=(self.research_job is not None or self.research_stage=='BACKLOG') and self.research_stage!='WAITING_FOR_PRODUCER' and research_age>60,research_job=self.research_job,queue_depth=self.jobs.qsize(),queue_capacity=self.jobs.maxsize,accepted=self.accepted,finished=self.finished,failed=self.failed,async_research=self.async_research)
        self.client.set(f'{PREFIX}:status',json.dumps(dict(payload,updated_ms=ms,worker_version=VERSION,fast_stage=self.fast_stage,research_queue=health['queue_depth'])),ex=45)
        self.client.set(f'{PERF_PREFIX}:health',json.dumps(health),ex=45)
        self.client.set(f'{ADAPT_PREFIX}:health',json.dumps(dict(health,adaptive_close=self.adaptive_close,cache_history=self.cache_history)),ex=45)
        self.client.set(f'{EARLY_PREFIX}:health',json.dumps(dict(health,adaptive_close=self.adaptive_close,cache_history=self.cache_history,symbol_early=self.symbol_early,early_epoch=self.early_epoch,source_id=self.source_id)),ex=45)
    def heartbeat(self):
        gate=self.producer()
        with self.health_lock: self._write_health(gate)
    def start_research(self):
        if self.async_research and self.thread is None:
            self.thread=threading.Thread(target=self._research_loop,name='rsi-research',daemon=True); self.thread.start()
    def _research_loop(self):
        while not self.stop.is_set() or not self.jobs.empty():
            try:
                phase,producer=self.producer()
                if phase!='RUNNING':
                    self.research_progress('WAITING_FOR_PRODUCER')
                    if self.stop.wait(.5): break
                    continue
                try: job=self.jobs.get(timeout=.25)
                except queue.Empty:
                    self.research_progress('IDLE')
                    # Only the research lane owns post_pending/backlog state.
                    if producer.get('service_id')==self.research_source:
                        self.research_progress('BACKLOG')
                        self.drain_backlog(list(self.post_ready),int(time.time()*1000))
                        self.research_progress('IDLE')
                    continue
                try:
                    with self.health_lock: self.research_job={'tf':job[0],'close_ms':job[1],'source_id':job[2],'job_seq':job[-1]}
                    while True:
                        try: ready=self.producer()[0]=='RUNNING'
                        except Exception: ready=False; LOG.exception('Research gate unavailable')
                        if ready: break
                        self.research_progress('WAITING_FOR_PRODUCER')
                        if self.stop.wait(.5):
                            LOG.error('Shutdown with unprocessed captured job tf=%s close=%s',job[0],job[1]); return
                    self._execute_job(job)
                finally:
                    with self.health_lock: self.research_job=None
                    self.jobs.task_done()
            except Exception:
                LOG.exception('Research lane loop failed')
                if self.stop.wait(1): break
    def _submit(self,job):
        if not self.async_research:
            with self.health_lock: self.accepted+=1
            self._execute_job(job); return
        # Bounded queue: never silently evict a captured close. Backpressure is visible.
        while not self.stop.is_set():
            try:
                self.jobs.put(job,timeout=.25)
                with self.health_lock: self.accepted+=1
                self.progress('DISPATCHED'); return
            except queue.Full:
                self.progress('RESEARCH_BACKPRESSURE')
        raise RuntimeError('Research lane stopped before accepting captured close')
    def _execute_job(self,job):
        tf,target,source_id,snapshot,exhaustion,scans,post_bars,*extras,seq=job
        capture=extras[0] if extras else None
        with self.health_lock:
            self.research_job={'tf':tf,'close_ms':target,'source_id':source_id,'job_seq':seq}; self.research_timings={}
        started=time.monotonic(); ok=True; stages={}
        try:
            if self.research_source!=source_id:
                self.post_ready.clear(); self.post_pending.clear(); self.backlog_last=None; self.backlog_cursor=0; self.research_source=source_id
            self.research_progress('ARCHIVE')
            if self.archive:
                try: self.archive.save(snapshot); stages['archive']='OK'
                except Exception:
                    ok=False; stages['archive']='ERROR'; LOG.exception('Archive save failed for %s',tf)
            self.research_progress('REGISTRY')
            if exhaustion is not None and self.registry is not None:
                try:
                    inserted=self.registry.save(exhaustion,scans,snapshot)
                    info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),inserted=inserted,candidates=len(exhaustion['events']))
                    LOG.info('Registry %s close=%s inserted=%s',tf,target,inserted)
                except Exception as exc:
                    ok=False; info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc)); LOG.exception('Registry save failed for %s',tf)
                self.client.set(registry_status_key(tf),json.dumps(info)); stages['registry']=info['phase']
            if capture is not None and self.pump_registry is not None:
                from engine.live.data.rsi_pump_p02_registry_v2 import STATUS
                self.research_progress('P02_REGISTRY')
                try:
                    info=dict(phase='OK',**self.pump_registry.advance(capture,post_bars))
                except Exception as exc:
                    info=dict(phase='ERROR',error=str(exc)); LOG.exception('P02 registry failed')
                stages['pump_p02']=info['phase']
                self.client.set(STATUS,json.dumps(dict(info,run_id=self.run_id,source_id=source_id,close_ms=target,updated_ms=int(time.time()*1000))))
            stages.update(self._follow(tf,target,source_id,post_bars,snapshot['generated_ms']))
            ok=ok and all(v=='OK' for v in stages.values())
        except Exception:
            ok=False; LOG.exception('Research job failed %s close=%s',tf,target)
        finally:
            ms=int(time.time()*1000)
            self.research_progress('IDLE')
            with self.health_lock:
                stage_ms=dict(self.research_timings); self.finished+=1; self.failed+=int(not ok); self.research_job=None
            self.client.set(f'{PERF_PREFIX}:research:{tf}',json.dumps(dict(phase='OK' if ok else 'ERROR',run_id=self.run_id,source_id=source_id,close_ms=target,updated_ms=ms,lag_ms=ms-target,duration_ms=round((time.monotonic()-started)*1000),stages=stages,stage_ms=stage_ms,job_seq=seq)))
    def audit_previous_run(self,active):
        # Persist last known unmatched/failed previous-run watermark before overwriting it.
        # This is an audit marker, not a replay or a claim of exact lost-job counts.
        for tf in active:
            if tf in self.recovery_checked: continue
            a,b=self.client.mget([f'{PERF_PREFIX}:live:{tf}',f'{PERF_PREFIX}:research:{tf}'])
            live=json.loads(a) if a else {}; research=json.loads(b) if b else {}
            if live.get('job_seq') is not None and live.get('run_id')!=self.run_id:
                if live.get('run_id')!=research.get('run_id') or live.get('job_seq')!=research.get('job_seq') or research.get('phase')!='OK':
                    marker=dict(phase='UNVERIFIED_PREVIOUS_RESEARCH',detected_ms=int(time.time()*1000),live=live,research=research or None)
                    self.client.set(f'{PERF_PREFIX}:recovery:{tf}',json.dumps(marker))
                    LOG.warning('Prior research watermark not confirmed tf=%s close=%s',tf,live.get('close_ms'))
            self.recovery_checked.add(tf)

    def target_for(self,clock,tf):
        return boundary(clock,tf,0 if self.adaptive_close and tf=='1m' else self.settle*1000)

    def readiness_probe(self,tf,target,clock):
        # last-closed is a hint, not proof: history still validates every bar.
        r=self.readiness.get(tf)
        if r is None or r['target']!=target:
            r=dict(target=target,probes=0,probe_ms=0.,ready_count=None,ready_lag_ms=None); self.readiness[tf]=r
        if clock>=target+self.settle*1000: return True,'TIMEOUT',r
        self.progress(f'WAIT_CLOSE:{tf}')
        t=time.monotonic()
        values=self.client.mget([last_closed_key(symbol,tf) for symbol in self.symbols])
        r['probes']+=1
        r['ready_count']=sum(b is not None and b['timestamp']+TF_MS[tf]==target for b in (normalized_bar(raw,symbol,tf) for symbol,raw in zip(self.symbols,values)))
        r['probe_ms']+=(time.monotonic()-t)*1000
        if r['ready_count']==len(self.symbols):
            observed=int(time.time()*1000) if self.async_research else clock
            if r['ready_lag_ms'] is None: r['ready_lag_ms']=max(0,observed-target)
            return True,'ALL_MARKERS',r
        return False,'WAITING',r

    def record_latency(self,tf,live):
        if tf!='1m': return
        target=live['close_ms']
        if self.latency_target==target: return
        bootstrap=self.latency_target is None
        self.latency_target=target
        if not bootstrap:
            self.latencies.append(dict(lag=live['lag_ms'],compute=live['compute_ms'],read=live['redis_read_ms'],full=live['received']==live['expected'],mode=live['readiness_mode']))
        stats=dict(version=VERSION,run_id=self.run_id,source_id=self.source_id,updated_ms=live['updated_ms'],last_close_ms=target,bootstrap_excluded=True,window=180,full_count=sum(x['full'] for x in self.latencies),partial_count=sum(not x['full'] for x in self.latencies),timeout_count=sum(x['mode'] in ('TIMEOUT','HISTORY_TIMEOUT') for x in self.latencies))
        for key in ('lag','compute','read'): stats[key+'_ms']=latency_stats([x[key] for x in self.latencies])
        self.client.set(f'{ADAPT_PREFIX}:latency:1m',json.dumps(stats))
        self.client.set(f'{EARLY_PREFIX}:latency:1m',json.dumps(stats))

    def _scan_group(self,tf,target,state,flight,group,markers=None):
        post_bars=flight['bars']
        t=time.monotonic()
        pipe=self.client.pipeline(transaction=False)
        for symbol in group: pipe.lrange(history_key(symbol,tf),0,-1)
        results=pipe.execute(); flight['read_s']+=time.monotonic()-t; t=time.monotonic()
        for symbol,raw in zip(group,results):
            cache=self.parsed_cache.setdefault(symbol,{}) if self.cache_history and tf=='1m' and len(raw)<=400 else None
            bars=closed_suffix(raw,symbol,tf,target,parsed_cache=cache,counters=flight['counters'])
            if markers is not None and symbol in markers and (not bars or bars[-1]!=markers[symbol]): bars=[]
            if bars and (self.lifecycle is not None or self.structures is not None or (tf=='1m' and self.pump_registry is not None)): post_bars[symbol]=bars
            else: post_bars.pop(symbol,None)
            prices=[b['close'] for b in bars]; series,states=wilder_bundle(prices,include_states=self.exhaustion and self.registry is not None) if bars else ({},{})
            row=summarize(symbol,tf,bars,series_by_period=series)
            if row is not None: state['rows'][symbol]=row
            else: state['rows'].pop(symbol,None); state['scans'].pop(symbol,None)
            if self.exhaustion and bars:
                try: state['scans'][symbol]=scan_bars(symbol,tf,bars,with_evidence=self.registry is not None,series_by_period=series,states_by_period=states if self.registry is not None else None)
                except Exception:
                    state['scans'].pop(symbol,None); LOG.exception('Exhaustion scan failed for %s %s',symbol,tf)
            if self.pump_p02 and tf=='1m':
                try:
                    from engine.live.data.rsi_pump_p02_live_v1 import scan_profile
                    state.setdefault('pump_p02',{})[symbol]=scan_profile(symbol,bars,series.get(6,[]),target)
                except Exception:
                    state.setdefault('pump_p02',{})[symbol]=dict(status='ERROR',events=[])
                    LOG.exception('Pump P02 scan failed for %s; legacy scanner unchanged',symbol)
        flight['compute_s']+=time.monotonic()-t

    def _early_scan(self,state,target,clock,source_id):
        """Read and publish ready symbols in microbatches; no global barrier.

        Marker is only an observation of readiness; exact target history and
        equality to the marker are checked before an early result is emitted.
        All legacy aggregate/research work still uses the captured scan data.
        """
        flight=state.get('inflight')
        if flight is None:
            if state.get('published'):
                state['rows'].clear(); state['scans'].clear(); state.pop('pump_p02',None); state.pop('pump_published',None)
            flight=dict(pending=[],offset=0,bars={},read_s=0.,compute_s=0.,started=None,
                        readiness_mode='WAITING',readiness=dict(probes=0,probe_ms=0.,ready_count=0,ready_lag_ms=None),
                        counters={},done=set(),observed={},symbol_times={},first_scan_ms=None)
            state['inflight']=flight
        def now(): return int(time.time()*1000) if self.async_research else clock
        deadline=target+self.settle*1000
        r=flight['readiness']; remaining=[sym for sym in self.symbols if sym not in flight['done']]
        self.progress('WAIT_CLOSE:1m'); t=time.monotonic()
        values=self.client.mget([last_closed_key(sym,'1m') for sym in remaining]) if remaining else []
        markers={sym:b for sym,raw in zip(remaining,values) if (b:=normalized_bar(raw,sym,'1m')) is not None and b['timestamp']+TF_MS['1m']==target}
        observed=now(); r['probes']+=1; r['probe_ms']+=(time.monotonic()-t)*1000
        for sym in markers: flight['observed'].setdefault(sym,observed)
        r['ready_count']=len(flight['observed'])
        if r['ready_count']==len(self.symbols) and r['ready_lag_ms'] is None: r['ready_lag_ms']=max(0,observed-target)
        timed_out=observed>=deadline
        group_symbols=remaining if timed_out else [sym for sym in remaining if sym in markers]
        for i in range(0,len(group_symbols),16):
            group=group_symbols[i:i+16]
            if flight['started'] is None: flight['started']=time.monotonic(); flight['first_scan_ms']=now()
            self.progress(f'EARLY_SCAN:1m:{len(flight["done"])}/{len(self.symbols)}')
            self._scan_group('1m',target,state,flight,group,markers)
            gate,latest=self.producer()
            if gate!='RUNNING' or latest.get('service_id')!=source_id:
                self.state.pop('1m',None); self.early_epoch=uuid.uuid4().hex; self.status(gate if gate!='RUNNING' else 'SOURCE_CHANGED',producer_phase=latest.get('phase')); return None
            # A symbol snapshot (not an order or a durable event). Consumer must
            # verify current health/run/source/close. TTL bounds stale exposure.
            for sym in group:
                row=state['rows'].get(sym); scan=state['scans'].get(sym)
                if row is None or (self.exhaustion and scan is None): continue
                published=now(); seen=flight['observed'].get(sym)
                payload=dict(version=VERSION,run_id=self.run_id,source_id=source_id,early_epoch=self.early_epoch,tf='1m',symbol=sym,
                             close_ms=target,updated_ms=published,lag_ms=published-target,
                             bootstrap=self.latency_target is None,deadline_reached=timed_out,
                             marker_observed_ms=seen,after_marker_ms=None if seen is None else max(0,published-seen),
                             readiness_mode='MARKER' if sym in markers else 'HISTORY_TIMEOUT',
                             row=row,eligible=scan['eligible'] if scan else [],events=scan['events'] if scan else [],
                             new_events=[e for e in scan['events'] if e['confirmed_ms']==target] if scan else [])
                if self.pump_p02:
                    result=state.get('pump_p02',{}).get(sym,dict(status='ERROR',events=[]))
                    payload['pump_p02']=dict(status=result['status'],new_events=[e for e in result['events'] if e['close_ms']==target])
                self.client.set(symbol_key(sym),json.dumps(payload,allow_nan=False,separators=(',',':')),ex=120)
                acked=now()
                if self.pump_registry is not None and self.pump_p02:
                    state.setdefault('pump_published',{})[sym]=[dict(e,published_ms=acked,marker_observed_ms=seen) for e in payload['pump_p02']['new_events']]
                flight['done'].add(sym); flight['symbol_times'][sym]=(acked-target,None if seen is None or sym not in markers else max(0,acked-seen))
        if len(flight['done'])<len(self.symbols) and not timed_out:
            self.progress('WAIT_CLOSE:1m'); return None
        if flight['started'] is None: flight['started']=time.monotonic(); flight['first_scan_ms']=now()
        # On deadline keep only valid captured data; retries retain legacy semantics.
        flight['readiness_mode']='ALL_MARKERS' if not timed_out and r['ready_count']==len(self.symbols) and len(flight['done'])==len(self.symbols) else ('HISTORY_TIMEOUT' if r['ready_count']==len(self.symbols) and len(flight['done'])<len(self.symbols) else 'TIMEOUT')
        return flight

    def tick(self,now_ms):
        self.progress('CHECK_PRODUCER')
        phase,status=self.producer()
        if phase!='RUNNING':
            if self.symbol_early and '1m' in self.state:
                self.state.pop('1m',None); self.parsed_cache.clear(); self.early_epoch=uuid.uuid4().hex
            self.status(phase,producer_phase=status.get('phase')); return
        active=[t for t in TF_MS if t in [str(x).lower() for x in status.get('timeframes',[])]]
        source_id=status.get('service_id')
        if source_id!=self.source_id:
            self.state.clear(); self.parsed_cache.clear(); self.readiness.clear(); self.latencies.clear(); self.latency_target=None; self.source_id=source_id; self.early_epoch=uuid.uuid4().hex
        self.audit_previous_run(active)
        self.status('RUNNING',active_tfs=active,expected_symbols=len(self.symbols),producer_symbols=status.get('symbols'),source_id=source_id,exhaustion_enabled=self.exhaustion,registry_enabled=self.exhaustion and self.registry is not None,post_enabled=self.lifecycle is not None,post_rsi_enabled=self.post_rsi is not None,post_rsi_backlog_enabled=self.post_rsi is not None and self.lifecycle is not None,structures_enabled=self.structures is not None)
        self.start_research()
        for tf in sorted(active,key=lambda t: TF_MS[t]):
            # Production rechecks the current clock; don't start a slower scan if a 1m close is due.
            clock=int(time.time()*1000) if self.async_research else now_ms
            if tf!='1m' and '1m' in active:
                current_1m=self.target_for(clock,'1m')
                if self.state.get('1m',{}).get('target',-1)<current_1m: break
                if self.async_research and current_1m+TF_MS['1m']+(0 if self.adaptive_close else self.settle*1000)-clock<5000: break
            target=self.target_for(clock,tf)
            state=self.state.get(tf)
            if state and state['target']==target:
                if not state.get('inflight') and state.get('published') and (all(s in state['rows'] and state['rows'][s]['bars']>max(PERIODS) and (not self.exhaustion or s in state['scans']) for s in self.symbols) or clock-state['attempt']<self.retry*1000): continue
            else:
                if state and state.get('inflight'):
                    LOG.warning('Unfinished scan superseded tf=%s old=%s new=%s',tf,state['target'],target)
                state={'target':target,'rows':{},'attempt':0,'scans':{}}; self.state[tf]=state
            flight=state.get('inflight')
            adaptive=self.adaptive_close and tf=='1m'
            early=self.symbol_early and tf=='1m'
            if early:
                flight=self._early_scan(state,target,clock,source_id)
                if flight is None: return
            elif flight is None:
                mode='FIXED'; readiness={}
                if adaptive:
                    ready,mode,readiness=self.readiness_probe(tf,target,clock)
                    if not ready: return
                    if state.get('published'):
                        state['rows'].clear(); state['scans'].clear()

                pending=[s for s in self.symbols if s not in state['rows'] or state['rows'][s]['bars']<=max(PERIODS) or (self.exhaustion and s not in state['scans'])]
                flight=dict(pending=pending,offset=0,bars={},read_s=0.,compute_s=0.,started=time.monotonic(),readiness_mode=mode,readiness=readiness,counters={})
                state['inflight']=flight
            pending=flight['pending']; post_bars=flight['bars']; started=flight['started']
            for start in range(flight['offset'],len(pending),32):
                if self.async_research and tf!='1m' and '1m' in active and self.state.get('1m',{}).get('target',-1)<self.target_for(int(time.time()*1000),'1m'):
                    # Cooperative yield: preserve the exact-target work and resume after 1m.
                    self.progress(f'YIELD:{tf}:{start}/{len(pending)}'); return
                self.progress(f'SCAN:{tf}:{start}/{len(pending)}')
                group=pending[start:start+32]
                self._scan_group(tf,target,state,flight,group)
                flight['offset']=start+len(group)
            read_s=flight['read_s']; compute_s=flight['compute_s']
            # Reject a scan spanning a replay transition or producer restart.
            gate,latest=self.producer()
            if gate!='RUNNING' or latest.get('service_id')!=source_id:
                self.state.pop(tf,None)
                if early: self.early_epoch=uuid.uuid4().hex
                self.status(gate if gate!='RUNNING' else 'SOURCE_CHANGED',producer_phase=latest.get('phase')); return
            # Markers do not prove a valid history. No early partial publication.
            if adaptive and not early and len(state['rows'])<len(self.symbols):
                if (int(time.time()*1000) if self.async_research else clock)<target+self.settle*1000:
                    state['rows'].clear(); state['scans'].clear(); state.pop('inflight',None)
                    self.progress('WAIT_VALID_HISTORY:1m'); return
                if flight['readiness_mode']=='ALL_MARKERS': flight['readiness_mode']='HISTORY_TIMEOUT'
            state['attempt']=clock; rows=[state['rows'][s] for s in self.symbols if s in state['rows']]
            snapshot=dict(version=1,tf=tf,close_ms=target,generated_ms=int(time.time()*1000),source_id=source_id,expected=len(self.symbols),received=len(rows),missing=[s for s in self.symbols if s not in state['rows']],rows=rows,metrics={str(p):metrics(rows,p) for p in PERIODS})
            scans=dict(state['scans']); exhaustion=None
            self.progress(f'PUBLISH:{tf}')
            self.client.set(snapshot_key(tf),json.dumps(snapshot,allow_nan=False,separators=(',',':')))
            if self.exhaustion:
                exhaustion=build_snapshot(tf,target,source_id,len(self.symbols),scans,int(time.time()*1000))
                self.client.set(exhaustion_key(tf),json.dumps(exhaustion,allow_nan=False,separators=(',',':')))
                LOG.info('Exhaustion %s eligible=%s candidates=%s',tf,exhaustion['eligible'],len(exhaustion['events']))
            ms=int(time.time()*1000); previous=self.last_live.get(tf)
            if previous is None:
                prior=self.client.mget([f'{PERF_PREFIX}:live:{tf}'])[0]
                if prior:
                    old=json.loads(prior); previous=old.get('close_ms'); self.gap_counts[tf]=old.get('skipped_boundaries_total',0)
            skipped=max(0,(target-previous)//TF_MS[tf]-1) if previous is not None else 0
            self.gap_counts[tf]=self.gap_counts.get(tf,0)+skipped; self.last_live[tf]=target
            needs_research=any(x is not None for x in (self.archive,self.registry,self.lifecycle,self.structures)) or (early and self.pump_registry is not None)
            self.submission_seq+=1
            seq=self.submission_seq if needs_research else None
            live=dict(job_seq=seq,run_id=self.run_id,source_id=source_id,close_ms=target,updated_ms=ms,lag_ms=ms-target,duration_ms=round((time.monotonic()-started)*1000),redis_read_ms=round(read_s*1000),compute_ms=round(compute_s*1000),received=len(rows),expected=len(self.symbols),skipped_boundaries=skipped,skipped_boundaries_total=self.gap_counts[tf],candidates=len(exhaustion['events']) if exhaustion is not None else None)
            r=flight['readiness']; counters=flight['counters']
            live.update(worker_version=VERSION,readiness_mode=flight['readiness_mode'],marker_count=r.get('ready_count'),marker_ready_lag_ms=r.get('ready_lag_ms'),readiness_probes=r.get('probes',0),readiness_probe_ms=round(r.get('probe_ms',0)),pre_scan_ms=max(0,live['lag_ms']-live['duration_ms']),cache_hits=counters.get('cache_hits',0),cache_misses=counters.get('cache_misses',0),valid_rsi21=sum(row.get('rsi_21') is not None for row in rows))
            if early:
                times=list(flight['symbol_times'].values())
                live.update(symbol_published=len(times),first_scan_lag_ms=flight['first_scan_ms']-target,
                            first_symbol_lag_ms=min((x[0] for x in times),default=None),
                            active_scan_ms=round((read_s+compute_s)*1000),
                            symbol_lag_ms=latency_stats([x[0] for x in times]),
                            symbol_after_marker_ms=latency_stats([x[1] for x in times if x[1] is not None]))
            self.client.set(f'{EARLY_PREFIX}:live:{tf}',json.dumps(live))
            self.client.set(f'{PERF_PREFIX}:live:{tf}',json.dumps(live))
            self.client.set(f'{ADAPT_PREFIX}:live:{tf}',json.dumps(live))
            pump_bootstrap=state.setdefault('pump_bootstrap',self.latency_target is None) if early and self.pump_p02 else False
            self.record_latency(tf,live)
            capture=None
            if early and self.pump_p02:
                try:
                    from engine.live.data.rsi_pump_p02_live_v1 import KEY,PROFILE,FILTER
                    results=state.get('pump_p02',{})
                    eligible=sum(x['status']=='OK' for x in results.values())
                    events=sorted((e for x in results.values() for e in x['events']),key=lambda e:(-e['close_ms'],e['symbol'],e['event_id']))
                    counts={k:sum(x['status']==k for x in results.values()) for k in sorted({x['status'] for x in results.values()})}
                    counts['NOT_SCANNED']=len(self.symbols)-len(results)
                    pump=dict(profile=PROFILE,filters=FILTER,run_id=self.run_id,source_id=source_id,early_epoch=self.early_epoch,close_ms=target,updated_ms=int(time.time()*1000),expected=len(self.symbols),eligible=eligible,counts=counts,events=events,bootstrap=pump_bootstrap)
                    if self.pump_registry is not None:
                        capture=dict(profile=PROFILE,run_id=self.run_id,source_id=source_id,early_epoch=self.early_epoch,close_ms=target,bootstrap=pump_bootstrap,expected=len(self.symbols),eligible=eligible,counts=counts,skipped_boundaries=skipped,published_events=[e for es in state.get('pump_published',{}).values() for e in es])
                    self.client.set(KEY,json.dumps(pump,allow_nan=False,separators=(',',':')),ex=120)
                    LOG.info('Pump P02 1m close=%s eligible=%s/%s new=%s recent=%s',target,eligible,len(self.symbols),sum(e['close_ms']==target for e in events),len(events))
                except Exception:
                    LOG.exception('Pump P02 aggregate publication failed; legacy scanner unchanged')
            if skipped: LOG.warning('RSI GAP %s previous=%s target=%s skipped=%s (not reconstructed)',tf,previous,target,skipped)
            LOG.info('LIVE %s close=%s coverage=%s/%s lag_ms=%s compute_ms=%s queue=%s',tf,target,len(rows),len(self.symbols),live['lag_ms'],live['compute_ms'],self.jobs.qsize())
            if needs_research:
                self._submit((tf,target,source_id,snapshot,exhaustion,scans,post_bars,capture,seq) if capture is not None else (tf,target,source_id,snapshot,exhaustion,scans,post_bars,seq))
            state['published']=True; state.pop('inflight',None)
        if not self.async_research: self.drain_backlog(active,now_ms)
        self.progress('IDLE')
    def _follow(self,tf,target,source_id,post_bars,observed_ms):
        stages={}
        if self.lifecycle is not None:
            self.research_progress("POST_PRICE")
            try:
                result=self.lifecycle.advance(tf,target,post_bars)
                info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),states=result)
                LOG.info('POST %s close=%s states=%s',tf,target,result)
            except Exception as exc:
                info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc))
                LOG.exception('POST update failed for %s; live scanner continues',tf)
            self.client.set(post_status_key(tf),json.dumps(info)); stages['post']=info['phase']
        if self.post_rsi is not None and self.lifecycle is not None and info.get('phase')!='OK':
            self.post_ready.pop(tf,None); self.post_pending.pop(tf,None)
            self.client.set(post_rsi_status_key(tf),json.dumps(dict(phase='WAITING_FOR_POST',close_ms=target,updated_ms=int(time.time()*1000)))); stages['post_rsi']='WAITING_FOR_POST'
        if self.post_rsi is not None and self.lifecycle is not None and info.get('phase')=='OK':
            self.post_ready[tf]=target
            self.research_progress("POST_RSI")
            stages['post_rsi']=self._post_batch(tf,target,backlog=False)
        if self.structures is not None:
            self.research_progress("STRUCTURES")
            try:
                result=self.structures.advance(tf,target,post_bars,source_id,observed_ms)
                structure_info=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),**result)
                LOG.info('RSI Structures %s close=%s %s',tf,target,result)
            except Exception as exc:
                structure_info=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc))
                LOG.exception('RSI structures failed for %s; previous layers continue',tf)
            self.client.set(structure_status_key(tf),json.dumps(structure_info)); stages['structures']=structure_info['phase']
        return stages

    def _post_batch(self,tf,target,backlog):
        try:
            follow=(self.post_rsi.advance(tf,target,limit=100,budget_s=1.0)
                    if backlog else (self.post_rsi.advance(tf,target,limit=400,budget_s=3.0) if self.async_research else self.post_rsi.advance(tf,target)))
            self.post_pending[tf]=follow['pending']
            ri=dict(phase='OK',close_ms=target,updated_ms=int(time.time()*1000),mode='BACKLOG' if backlog else 'CLOSE',**follow)
            LOG.info('POST RSI %s close=%s %s',tf,target,ri)
        except Exception as exc:
            self.post_pending[tf]=None  # retry, do not block the scanner
            ri=dict(phase='ERROR',close_ms=target,updated_ms=int(time.time()*1000),error=str(exc),mode='BACKLOG' if backlog else 'CLOSE')
            LOG.exception('POST RSI failed for %s; previous layers continue',tf)
        self.client.set(post_rsi_status_key(tf),json.dumps(ri))
        return ri['phase']

    def drain_backlog(self,active,now_ms):
        # Called only after READY/live checks and live close processing. No market history reads.
        if self.post_rsi is None or self.lifecycle is None: return
        if self.backlog_last is not None and now_ms-self.backlog_last<(2000 if self.async_research else 15000): return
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
    parser.add_argument('--sync-research',action='store_true',help='Diagnostic fallback; research runs inline')
    parser.add_argument('--research-queue-size',type=int,default=8)
    parser.add_argument('--settle-seconds',type=int,default=8,help='Fixed settle for other TFs; maximum marker wait for adaptive 1m')
    parser.add_argument('--fixed-close',action='store_true',help='Disable adaptive 1m readiness, retain fixed settle')
    parser.add_argument('--batch-close',action='store_true',help='Disable early per-symbol publication; use V3.4.2 global readiness')
    parser.add_argument('--no-pump-p02-registry',action='store_true',help='Disable P02 prospective persistence')
    parser.add_argument('--no-pump-p02',action='store_true',help='Disable experimental Pump P02 live profile')
    parser.add_argument('--no-history-cache',action='store_true',help='Disable exact serialized 1m cache')
    parser.add_argument('--structures-max-mib',type=int,default=512)
    parser.add_argument('--registry-min-free-gib',type=float,default=2)
    parser.add_argument('--registry-max-gib',type=float,default=2)
    args=parser.parse_args()
    if args.registry_min_free_gib<0 or args.registry_max_gib<0.001: parser.error('invalid registry storage limits')
    if args.structures_max_mib<1: parser.error('invalid structural storage limit')
    if not 1<=args.research_queue_size<=16 or not 0<=args.settle_seconds<=30: parser.error('invalid queue or settle settings')
    if args.retention_days<1: parser.error('retention must be >=1')
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    client=redis.Redis(host=os.getenv('REDIS_HOST','127.0.0.1'),port=int(os.getenv('REDIS_PORT','6379')),db=int(os.getenv('REDIS_DB','0')),decode_responses=True,socket_timeout=10,socket_connect_timeout=5)
    archive=None if args.no_archive else Archive(args.archive,args.retention_days)
    registry=None if args.no_registry or args.no_exhaustion else Registry(registry_path(),int(args.registry_min_free_gib*GIB),int(args.registry_max_gib*GIB))
    from engine.live.data.rsi_pump_p02_registry_v2 import P02Registry
    worker=Worker(client,load_symbols(args.symbols),archive,exhaustion=not args.no_exhaustion,registry=registry,lifecycle=None if args.no_post or registry is None else Lifecycle(registry),post_rsi=None if args.no_post or args.no_post_rsi or registry is None else PostRSI(registry),structures=None if args.no_structures else StructuralRegistry(min_free=int(args.registry_min_free_gib*GIB),max_bytes=args.structures_max_mib*1024**2),async_research=not(args.once or args.sync_research),queue_size=args.research_queue_size,settle=args.settle_seconds,adaptive_close=not args.fixed_close,cache_history=not args.no_history_cache,symbol_early=not args.batch_close,pump_p02=not(args.no_pump_p02 or args.no_exhaustion),pump_registry=None if args.no_pump_p02_registry or args.once or args.sync_research else P02Registry(min_free=int(args.registry_min_free_gib*GIB)))
    # Independent supervisor renews the same lease even during slow research transactions.
    lock=client.lock(f'{PREFIX}:worker-lock',timeout=180,blocking_timeout=0,thread_local=False)
    if not lock.acquire(): raise SystemExit('RSI worker already running')
    supervisor_stop=threading.Event()
    def supervise():
        while not supervisor_stop.wait(5):
            try:
                lock.reacquire()
                worker.heartbeat()
                with worker.health_lock:
                    stalled_fast=time.monotonic()-worker.fast_at>180 and (worker.async_research or worker.research_job is None)
                    stalled_research=(worker.research_job is not None or worker.research_stage=='BACKLOG') and worker.research_stage!='WAITING_FOR_PRODUCER' and time.monotonic()-worker.research_at>180
                if stalled_fast or stalled_research:
                    LOG.error('RSI progress watchdog expired: fast=%s research=%s; fail-stop',stalled_fast,stalled_research)
                    os._exit(4)
            except Exception:
                LOG.exception('RSI lease/health supervision failed; fail-stop to prevent concurrent writers')
                os._exit(2)
    supervisor=threading.Thread(target=supervise,name='rsi-supervisor',daemon=True); supervisor.start()
    shutdown=threading.Event()
    # PM2 sends SIGINT; defer termination until current tick and research drain.
    def request_shutdown(signum,frame): shutdown.set()
    signal.signal(signal.SIGINT,request_shutdown); signal.signal(signal.SIGTERM,request_shutdown)
    try:
        while not shutdown.is_set():
            try: worker.tick(int(time.time()*1000))
            except Exception:
                LOG.exception('RSI worker tick failed')
                if args.once: raise
                try: worker.status('ERROR')
                except Exception: pass
            if args.once: break
            shutdown.wait((.2 if worker.fast_stage in ('WAIT_CLOSE:1m','WAIT_VALID_HISTORY:1m') else .5) if worker.async_research else 3)
    finally:
        try: worker.status('STOPPING')
        except Exception: LOG.exception('Could not publish shutdown status')
        worker.stop.set()
        if worker.thread is not None:
            worker.thread.join(timeout=30)
            if worker.thread.is_alive():
                LOG.error('Research shutdown timed out; exit without releasing lease early')
                os._exit(3)
            if not worker.jobs.empty(): LOG.error('Unfinished queued research jobs=%s; audit live/research watermarks',worker.jobs.qsize())
        supervisor_stop.set(); supervisor.join(timeout=25)
        if supervisor.is_alive(): os._exit(3)
        if lock.owned(): lock.release()

if __name__=='__main__': main()

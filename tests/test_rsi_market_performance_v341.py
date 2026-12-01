import json
import threading
import time
import unittest
from unittest.mock import Mock, patch
from engine.live.data.rsi_market_core import TF_MS, PERIODS, PREFIX, snapshot_key, summarize, wilder
from engine.live.data.rsi_market_exhaustion import scan_bars, exhaustion_key
from engine.live.data.rsi_market_service import Worker, PERF_PREFIX
from engine.live.data.redis_market_data_protocol import history_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from test_rsi_market_v1 import FakeRedis, bar

STEP=60000
NOW=300*STEP+8000

def ready(tfs=('1m',),symbols=1):
    c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=tfs,service_id='A',symbols=symbols)); c.data[HEARTBEAT_KEY]='1'; return c

def history(c,tf,target,symbol='BTCUSDT',n=200):
    end=target//TF_MS[tf]
    c.history[history_key(symbol,tf)]=[bar(i,100+(i%9)*.1,s=symbol,tf=tf) for i in range(max(0,end-n),end)]

def get(c,k): return json.loads(c.data[k])

class PerformanceTests(unittest.TestCase):
    def test_reuse_wilder_identical_outputs(self):
        from engine.live.data.rsi_market_core import closed_suffix
        c=ready(); history(c,'1m',300*STEP,n=200)
        bars=closed_suffix(c.history[history_key('BTCUSDT','1m')],'BTCUSDT','1m',300*STEP)
        series={p:wilder([b['close'] for b in bars],p) for p in PERIODS}
        self.assertEqual(summarize('BTCUSDT','1m',bars),summarize('BTCUSDT','1m',bars,series_by_period=series))
        self.assertEqual(scan_bars('BTCUSDT','1m',bars,True),scan_bars('BTCUSDT','1m',bars,True,series_by_period=series))
    def test_priority_and_live_before_sqlite(self):
        c=ready(('4h','5m','1m'))
        for tf in ('1m','5m','4h'): history(c,tf,(NOW-8000)//TF_MS[tf]*TF_MS[tf])
        archive=Mock(); seen=[]
        def save(s):
            self.assertIn(snapshot_key(s['tf']),c.data); self.assertIn(exhaustion_key(s['tf']),c.data); seen.append(s['tf'])
        archive.save.side_effect=save
        w=Worker(c,['BTCUSDT'],archive,exhaustion=True); w.tick(NOW)
        self.assertEqual(seen,['1m','5m','4h'])
    def test_async_does_not_wait_for_slow_writer(self):
        c=ready(('1m','5m')); now=NOW
        for tf in ('1m','5m'): history(c,tf,(now-8000)//TF_MS[tf]*TF_MS[tf])
        entered=threading.Event(); release=threading.Event(); archive=Mock()
        def save(s): entered.set(); release.wait(5)
        archive.save.side_effect=save
        w=Worker(c,['BTCUSDT'],archive,exhaustion=True,async_research=True)
        try:
            with patch('engine.live.data.rsi_market_service.time.time',return_value=now/1000):
                w.tick(now); self.assertTrue(entered.wait(2)); self.assertIn(snapshot_key('5m'),c.data)
                self.assertEqual(w.finished,0); self.assertEqual(w.accepted,2)
                w.heartbeat(); self.assertEqual(get(c,PREFIX+':status')['phase'],'RUNNING')
            release.set(); w.jobs.join()
            self.assertEqual(w.finished,2); self.assertEqual(w.failed,0)
            self.assertEqual(get(c,PERF_PREFIX+':live:1m')['job_seq'],get(c,PERF_PREFIX+':research:1m')['job_seq'])
        finally: release.set(); w.stop.set(); w.thread.join(3)
        self.assertFalse(w.thread.is_alive())
    def test_no_false_running_heartbeat_on_stall_or_outage(self):
        c=ready(); w=Worker(c,['BTCUSDT']); history(c,'1m',300*STEP); w.tick(NOW)
        w.fast_at=time.monotonic()-50; w.heartbeat(); self.assertEqual(get(c,PREFIX+':status')['phase'],'STALLED')
        c.data.pop(HEARTBEAT_KEY); w.heartbeat(); self.assertEqual(get(c,PREFIX+':status')['phase'],'WAITING_FOR_PRODUCER')
        c.data[REPLAY_CLOCK_KEY]='replay'; w.heartbeat(); self.assertEqual(get(c,PREFIX+':status')['phase'],'REPLAY_BLOCKED')
    def test_gap_count_persists_across_worker_restart(self):
        c=ready(); history(c,'1m',300*STEP); Worker(c,['BTCUSDT']).tick(NOW)
        history(c,'1m',303*STEP); w=Worker(c,['BTCUSDT']); w.tick(NOW+3*STEP)
        self.assertEqual(get(c,PERF_PREFIX+':live:1m')['skipped_boundaries_total'],2)
        w.tick(NOW+3*STEP+1000); self.assertEqual(get(c,PERF_PREFIX+':live:1m')['skipped_boundaries_total'],2)
    def test_replay_transition_during_read_rejects_publish(self):
        c=ready(); history(c,'1m',300*STEP); original=c.pipeline
        def pipe(*a,**k):
            p=original(*a,**k); execute=p.execute
            def read(): c.data[REPLAY_CLOCK_KEY]='replay'; return execute()
            p.execute=read; return p
        c.pipeline=pipe
        w=Worker(c,['BTCUSDT'],exhaustion=True); w.tick(NOW)
        self.assertNotIn(snapshot_key('1m'),c.data); self.assertEqual(get(c,PREFIX+':status')['phase'],'REPLAY_BLOCKED')
    def test_source_change_during_read_rejects_publish(self):
        c=ready(); history(c,'1m',300*STEP); original=c.pipeline
        def pipe(*a,**k):
            p=original(*a,**k); execute=p.execute
            def read():
                d=get(c,STATUS_KEY); d['service_id']='B'; c.data[STATUS_KEY]=json.dumps(d); return execute()
            p.execute=read; return p
        c.pipeline=pipe
        w=Worker(c,['BTCUSDT']); w.tick(NOW)
        self.assertNotIn(snapshot_key('1m'),c.data); self.assertEqual(get(c,PREFIX+':status')['phase'],'SOURCE_CHANGED')
    def test_research_failure_visible_live_unchanged(self):
        c=ready(); history(c,'1m',300*STEP); archive=Mock(); archive.save.side_effect=OSError('disk')
        w=Worker(c,['BTCUSDT'],archive)
        with self.assertLogs('rsi-market',level='ERROR'): w.tick(NOW)
        self.assertIn(snapshot_key('1m'),c.data); self.assertEqual(get(c,PERF_PREFIX+':research:1m')['phase'],'ERROR'); self.assertEqual(w.failed,1)
    def test_slow_tf_yields_and_resumes(self):
        symbols=['S%02d'%i for i in range(40)]; c=ready(('1m','5m'),len(symbols)); clock=[NOW]
        for symbol in symbols:
            history(c,'1m',301*STEP,symbol,n=200); history(c,'5m',300*STEP,symbol,n=60)
        original=c.pipeline; seen=[]
        def pipe(*a,**k):
            p=original(*a,**k); execute=p.execute
            def read():
                result=execute(); seen.append(p.keys[:]);
                if any('5m' in key for key in p.keys) and clock[0]==NOW: clock[0]+=STEP
                return result
            p.execute=read; return p
        c.pipeline=pipe; w=Worker(c,symbols,async_research=True)
        try:
            with patch('engine.live.data.rsi_market_service.time.time',side_effect=lambda:clock[0]/1000):
                w.tick(NOW); self.assertNotIn(snapshot_key('5m'),c.data)
                self.assertEqual(w.state['5m']['inflight']['offset'],32)
                w.tick(clock[0]); self.assertEqual(get(c,snapshot_key('1m'))['close_ms'],301*STEP)
                self.assertEqual(get(c,snapshot_key('5m'))['received'],40)
                self.assertEqual(sum(len(keys) for keys in seen if any('5m' in k for k in keys)),40)
        finally: w.stop.set(); w.thread.join(3)
    def test_queue_backpressure_never_evicts(self):
        c=ready(); w=Worker(c,[],async_research=True,queue_size=1); w.jobs.put(('first',))
        done=threading.Event()
        def submit(): w._submit(('second',)); done.set()
        t=threading.Thread(target=submit); t.start()
        try:
            deadline=time.monotonic()+2
            while w.fast_stage!='RESEARCH_BACKPRESSURE' and time.monotonic()<deadline: time.sleep(.01)
            self.assertEqual(w.fast_stage,'RESEARCH_BACKPRESSURE'); self.assertFalse(done.is_set())
            w.backpressure_since=time.monotonic()-6; w.status('RUNNING',source_id='A'); self.assertEqual(get(c,PREFIX+':status')['phase'],'BACKPRESSURE')
            self.assertEqual(w.jobs.get(),('first',)); self.assertTrue(done.wait(2)); self.assertEqual(w.jobs.get(),('second',))
        finally: w.stop.set(); t.join(2)
    def test_read_only_audit_persisted_states(self):
        import tempfile, sqlite3
        from pathlib import Path
        from engine.live.data.rsi_market_audit_v341 import inspect
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'events.db'; c=sqlite3.connect(path)
            c.executescript("CREATE TABLE events(event_id TEXT,tf TEXT); CREATE TABLE post_tracking(event_id TEXT,state TEXT); INSERT INTO events VALUES ('1','1m'),('2','1m'); INSERT INTO post_tracking VALUES ('1','INCOMPLETE');"); c.close()
            fake=ready(); history(fake,'1m',300*STEP); Worker(fake,['BTCUSDT']).tick(NOW)
            keys=dict(fake.data); audit=inspect(fake,path,NOW)
            self.assertEqual(audit['persisted_post']['by_tf']['1m'],{'INCOMPLETE':1,'NO_TRACKING':1}); self.assertEqual(fake.data,keys)
    def test_async_archive_real_sqlite(self):
        import tempfile, sqlite3
        from pathlib import Path
        from engine.live.data.rsi_market_service import Archive
        with tempfile.TemporaryDirectory() as d:
            now=int(time.time()*1000); target=(now-8000)//STEP*STEP
            c=ready(); history(c,'1m',target); a=Archive(Path(d)/'archive.db',7)
            w=Worker(c,['BTCUSDT'],a,async_research=True)
            try:
                w.tick(now); w.jobs.join()
                self.assertEqual(w.failed,0)
                self.assertEqual(a.db.execute('SELECT close_ms FROM snapshots').fetchone()[0],target)
            finally: w.stop.set(); w.thread.join(3); a.db.close()
    def test_previous_run_unmatched_job_remains_auditable(self):
        c=ready(); history(c,'1m',300*STEP)
        c.data[PERF_PREFIX+':live:1m']=json.dumps(dict(run_id='old',job_seq=5,close_ms=299*STEP))
        c.data[PERF_PREFIX+':research:1m']=json.dumps(dict(run_id='old',job_seq=4,phase='OK',close_ms=298*STEP))
        Worker(c,['BTCUSDT'],archive=Mock()).tick(NOW)
        marker=get(c,PERF_PREFIX+':recovery:1m'); self.assertEqual(marker['live']['job_seq'],5); self.assertEqual(marker['phase'],'UNVERIFIED_PREVIOUS_RESEARCH')
        self.assertEqual(get(c,PERF_PREFIX+':research:1m')['phase'],'OK')

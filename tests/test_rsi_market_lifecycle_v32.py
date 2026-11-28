import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.live.data.rsi_market_lifecycle import Lifecycle, outcome, read_post, aggregate, status_key
from engine.live.data.rsi_market_registry import Registry, open_registry, get_event
from engine.live.data.rsi_market_core import closed_suffix
from engine.live.data.rsi_market_service import Worker
from engine.live.data.redis_market_data_protocol import STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY, history_key
from test_rsi_market_registry_v31 import sample
from test_rsi_market_v1 import FakeRedis, bar, STEP

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.reg=Registry(Path(self.tmp.name)/'events.sqlite3',min_free=0)
        self.e,self.scans,self.snap,self.market=sample()
        self.reg.save(self.snap,self.scans,self.market)
        self.id=self.e['event_id']; self.start=self.e['confirmed_ms']; self.lifecycle=Lifecycle(self.reg)
    def bars(self,n,offset=0):
        return closed_suffix([bar(self.start//STEP+i,100+i*.01) for i in range(offset,n)],'BTCUSDT','1m',self.start+n*STEP)
    def advance(self,n,bars=None):
        return self.lifecycle.advance('1m',self.start+n*STEP,{'BTCUSDT':self.bars(n) if bars is None else bars})
    def read(self):
        with open_registry(self.reg.path) as c: return read_post(c,self.id)
    def test_directional_metrics(self):
        bars=[dict(high=110,low=98,close=105),dict(high=106,low=90,close=95)]
        for short,expected in [(False,(-5,-5,10,10,1,2)),(True,(5,-5,10,10,2,1))]:
            actual=outcome(bars,100,short)
            for a,e in zip(actual,expected): self.assertAlmostEqual(a,e)
    def test_horizons_and_no_future(self):
        self.advance(4,self.bars(120)); t,p,m=self.read(); self.assertEqual(t['contiguous'],4); self.assertEqual(len(p),4); self.assertFalse(m)
        self.advance(10); t,p,m=self.read(); self.assertEqual([r['horizon'] for r in m],[5,10]); self.assertEqual(p[0]['timestamp'],self.start)
        self.advance(120); t,p,m=self.read(); self.assertEqual(t['state'],'COMPLETED'); self.assertEqual(len(p),120); self.assertEqual([r['horizon'] for r in m],[5,10,15,30,60,120])
        self.advance(130); self.assertEqual(self.read(),(t,p,m))
    def test_restart_immutable_and_no_duplicate_bars(self):
        with open_registry(self.reg.path) as c: before=get_event(c,self.id)
        self.advance(10); previous=self.read()
        self.lifecycle=Lifecycle(Registry(self.reg.path,min_free=0)); self.advance(10); self.assertEqual(previous,self.read())
        self.advance(15,self.bars(15,10)); t,p,m=self.read(); self.assertEqual(len(p),15)
        with open_registry(self.reg.path) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM post_bars').fetchone()[0],15); self.assertEqual(before,get_event(c,self.id))
    def test_gap_recovery_and_terminal_incomplete(self):
        self.advance(5); self.advance(10,self.bars(10,7)); t,p,m=self.read(); self.assertEqual(t['state'],'GAP'); self.assertEqual(len(p),5); self.assertEqual(len(m),1)
        self.advance(12); self.assertEqual(self.read()[0]['contiguous'],12)
        self.advance(145,[]); t,p,m=self.read(); self.assertEqual(t['state'],'INCOMPLETE'); self.assertEqual(len(p),12); self.assertEqual([x['horizon'] for x in m],[5,10])
    def test_read_before_migration_and_aggregate_denominator(self):
        self.assertEqual(self.read(),(None,[],[])); self.advance(5)
        with open_registry(self.reg.path) as c:
            a=aggregate(c,0,self.snap['generated_ms']+1,'1m',6,None,10)[0]; self.assertEqual(a['events'],1); self.assertEqual(a['evaluated'],0); self.assertIsNone(a['avg_return'])
            a=aggregate(c,0,self.snap['generated_ms']+1,'1m',6,None,5)[0]; self.assertEqual(a['evaluated'],1); self.assertEqual(a['discovery'],'LATE_OBSERVATION')
    def test_clock_rewind_does_not_regress(self):
        self.advance(10); before=self.read(); self.advance(5); self.assertEqual(before,self.read())
    def test_shared_bars_across_events(self):
        # Insert a second registry identity with exactly the same path, another RSI period.
        with closing(sqlite3.connect(self.reg.path)) as c, c:
            c.execute("INSERT INTO events SELECT event_id||'second',symbol,tf,9,kind,confirmed_ms,first_seen_ms,observed_close_ms,source_id,first_rsi,min_rsi,max_rsi,price_change_pct,rsi_change,payload FROM events WHERE event_id=?",(self.id,))
        self.advance(10)
        with open_registry(self.reg.path) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM post_bars').fetchone()[0],10)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM post_metrics').fetchone()[0],4)
    def test_storage_guard(self):
        self.lifecycle.registry.min_free=10**18
        with self.assertRaises(OSError): self.advance(5)
        self.assertEqual(self.read(),(None,[],[]))
    def test_worker_reuses_history_and_replay_blocked(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='source',symbols=1)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(120)]
        w=Worker(c,['BTCUSDT'],exhaustion=True,registry=self.reg,lifecycle=self.lifecycle)
        with patch('engine.live.data.rsi_market_service.scan_bars',return_value=self.scans['BTCUSDT']): w.tick(120*STEP+8000)
        self.assertEqual(c.reads,1); self.assertEqual(json.loads(c.data[status_key('1m')])['phase'],'OK')
        c.data[REPLAY_CLOCK_KEY]='replay'; w.tick(121*STEP+8000); self.assertEqual(c.reads,1)
    def test_worker_post_failure_keeps_live(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='source',symbols=1)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(120)]
        w=Worker(c,['BTCUSDT'],exhaustion=True,registry=self.reg,lifecycle=self.lifecycle)
        with patch.object(self.lifecycle,'advance',side_effect=OSError('disk')),self.assertLogs('rsi-market',level='ERROR'): w.tick(120*STEP+8000)
        self.assertEqual(json.loads(c.data[status_key('1m')])['phase'],'ERROR'); self.assertIn('rsi-market:v3:exhaustion:1m',c.data)

if __name__=='__main__': unittest.main()

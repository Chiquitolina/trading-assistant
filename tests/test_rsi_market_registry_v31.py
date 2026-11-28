import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.live.data.rsi_market_registry import Registry, evidence_for, open_registry, search, get_event, registry_status_key
from engine.live.data.rsi_market_exhaustion import detect_series, build_snapshot, exhaustion_key, scan_bars
from engine.live.data.rsi_market_core import PERIODS, metrics, closed_suffix
from engine.live.data.rsi_market_service import Worker
from engine.live.data.redis_market_data_protocol import STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY, history_key
from test_rsi_market_exhaustion_v3 import fixture
from test_rsi_market_v1 import FakeRedis, bar, STEP


def sample():
    bars,rsi=fixture([(90,91,103),(102,82,106)])
    event=detect_series('BTCUSDT','1m',6,bars,rsi)[0]
    scans={'BTCUSDT':dict(eligible=[6],events=[event],evidence={event['event_id']:evidence_for(event,bars,rsi)})}
    snap=build_snapshot('1m',120*STEP,'source',1,scans,120*STEP+9000)
    rows=[dict(symbol='BTCUSDT',rsi_6=55)]
    market=dict(rows=rows,metrics={str(p):metrics(rows,p) for p in PERIODS})
    return event,scans,snap,market


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'events.sqlite3'; self.reg=Registry(self.path,min_free=0)
    def test_first_observation_immutable_across_restart(self):
        e,s,snap,m=sample(); self.assertEqual(self.reg.save(snap,s,m),1)
        snap2=dict(snap,close_ms=121*STEP,generated_ms=121*STEP+9000)
        self.assertEqual(Registry(self.path,min_free=0).save(snap2,s,m),0)
        with open_registry(self.path) as conn:
            p=get_event(conn,e['event_id']); self.assertEqual(p['first_seen_ms'],snap['generated_ms']); self.assertEqual(p['event'],e); self.assertEqual(p['discovery'],'LATE_OBSERVATION'); self.assertEqual(conn.execute('SELECT COUNT(*) FROM events').fetchone()[0],1)
    def test_original_evidence_no_post(self):
        e,s,snap,m=sample(); self.reg.save(snap,s,m)
        with open_registry(self.path) as conn: p=get_event(conn,e['event_id'])
        self.assertEqual(p['evidence'][-1]['timestamp']+STEP,e['confirmed_ms']); self.assertEqual(p['observation_context']['percentile'],50)
        for a in e['anchors']:
            self.assertEqual(next(b['rsi'] for b in p['evidence'] if b['timestamp']+STEP==a['rsi_close_ms']),a['rsi'])
    def test_threshold_query_and_dates(self):
        e,s,snap,m=sample(); self.reg.save(snap,s,m)
        with open_registry(self.path) as c:
            args=(0,snap['generated_ms']+1)
            self.assertEqual(search(c,*args,tf='1m',period=6)[0],1)
            self.assertEqual(search(c,*args,require_all=True)[0],0)
            self.assertEqual(search(c,*args,high=95)[0],0)
            self.assertEqual(search(c,*args,high=95,extreme=False)[0],1)
            self.assertEqual(search(c,*args,symbol='ETH')[0],0)
            self.assertEqual(search(c,0,snap['generated_ms'])[0],0)
            self.assertEqual(search(c,*args,page=1)[1],[])
    def test_readonly_and_missing(self):
        with self.assertRaises(sqlite3.OperationalError):
            with open_registry(self.path): pass
        self.assertFalse(self.path.exists())
        e,s,snap,m=sample(); self.reg.save(snap,s,m)
        with open_registry(self.path) as conn:
            with self.assertRaises(sqlite3.OperationalError): conn.execute('DELETE FROM events')
    def test_invalid_evidence_rolls_back(self):
        e,s,snap,m=sample(); s[e['symbol']]['evidence'][e['event_id']][-1]['timestamp']+=STEP
        with self.assertRaises(ValueError): self.reg.save(snap,s,m)
        with open_registry(self.path) as c: self.assertEqual(c.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)
    def test_storage_guard(self):
        e,s,snap,m=sample()
        with self.assertRaises(OSError): Registry(self.path,min_free=10**18).save(snap,s,m)
        self.assertFalse(self.path.exists())
    def test_worker_registry_and_replay_no_extra_reads(self):
        e,s,snap,m=sample(); c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='source',symbols=1)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(120)]
        w=Worker(c,['BTCUSDT'],exhaustion=True,registry=self.reg)
        with patch('engine.live.data.rsi_market_service.scan_bars',return_value=s['BTCUSDT']): w.tick(120*STEP+8000)
        self.assertEqual(c.reads,1); self.assertEqual(json.loads(c.data[registry_status_key('1m')])['inserted'],1)
        self.assertNotIn('evidence',json.loads(c.data[exhaustion_key('1m')]))
        c.data[REPLAY_CLOCK_KEY]='replay'; w.tick(121*STEP+8000); self.assertEqual(c.reads,1)
    def test_worker_failure_keeps_live(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='source',symbols=1)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(200)]
        w=Worker(c,['BTCUSDT'],exhaustion=True,registry=Registry(self.path,min_free=10**18))
        with self.assertLogs('rsi-market',level='ERROR'): w.tick(200*STEP+8000)
        self.assertEqual(json.loads(c.data[registry_status_key('1m')])['phase'],'ERROR'); self.assertIn(exhaustion_key('1m'),c.data)
    def test_real_scan_evidence_optional(self):
        import random
        r=random.Random(0); price=100; bars=[]
        for i in range(400):
            price*=1+r.uniform(-.009,.009); bars.append(bar(i,price))
        bars=closed_suffix(bars,'BTCUSDT','1m',400*STEP)
        plain=scan_bars('BTCUSDT','1m',bars); rich=scan_bars('BTCUSDT','1m',bars,with_evidence=True)
        self.assertEqual(plain['events'],rich['events']); self.assertTrue(rich['events']); self.assertEqual(len(rich['evidence']),len(rich['events']))
        for e in rich['events']: self.assertEqual(rich['evidence'][e['event_id']][-1]['timestamp']+STEP,e['confirmed_ms'])
        from engine.live.data.rsi_market_core import summarize
        rows=[summarize('BTCUSDT','1m',bars)]
        snap=build_snapshot('1m',400*STEP,'real',1,{'BTCUSDT':rich},400*STEP+9000)
        market=dict(rows=rows,metrics={str(p):metrics(rows,p) for p in PERIODS})
        self.assertEqual(self.reg.save(snap,{'BTCUSDT':rich},market),len(rich['events']))

if __name__=='__main__': unittest.main()

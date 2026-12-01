import json
import random
import unittest
from unittest.mock import Mock, patch
from engine.live.data.rsi_market_core import (closed_suffix, PERIODS, wilder, wilder_bundle, summarize, snapshot_key)
from engine.live.data.rsi_market_exhaustion import scan_bars, exhaustion_key
from engine.live.data.rsi_market_post_rsi import wilder_states
from engine.live.data.rsi_market_service import Worker, ADAPT_PREFIX, PERF_PREFIX, latency_stats
from engine.live.data.redis_market_data_protocol import history_key, last_closed_key, STATUS_KEY, REPLAY_CLOCK_KEY
from test_rsi_market_v1 import bar
from test_rsi_market_performance_v341 import ready, get, history

STEP=60000
TARGET=500*STEP
SYMS=['BTCUSDT','ETHUSDT']

def put(c,s,target,marker=True,n=400):
    history(c,'1m',target,s,n)
    c.history[history_key(s,'1m')]=[json.dumps(b) for b in c.history[history_key(s,'1m')]]
    if marker: c.data[last_closed_key(s,'1m')]=c.history[history_key(s,'1m')][-1]

def tick(w,now):
    with patch('engine.live.data.rsi_market_service.time.time',return_value=now/1000): w.tick(now)

class AdaptiveTests(unittest.TestCase):
    def test_wait_then_publish_early(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP)
        w=Worker(c,SYMS,adaptive_close=True,exhaustion=True)
        tick(w,TARGET+500); self.assertNotIn(snapshot_key('1m'),c.data); self.assertEqual(c.reads,0)
        put(c,SYMS[1],TARGET); tick(w,TARGET+1500)
        l=get(c,ADAPT_PREFIX+':live:1m'); self.assertEqual(l['lag_ms'],1500); self.assertEqual(l['received'],2); self.assertEqual(l['readiness_mode'],'ALL_MARKERS')
        self.assertEqual(get(c,exhaustion_key('1m'))['scanned'],2)
        self.assertEqual(get(c,PERF_PREFIX+':live:1m'),l)
    def test_timeout_partial_and_retry(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP)
        a=Mock(); w=Worker(c,SYMS,a,adaptive_close=True,exhaustion=True)
        tick(w,TARGET+7999); self.assertNotIn(snapshot_key('1m'),c.data)
        tick(w,TARGET+8000); l=get(c,ADAPT_PREFIX+':live:1m'); self.assertEqual(l['received'],1); self.assertEqual(l['readiness_mode'],'TIMEOUT')
        put(c,SYMS[1],TARGET); tick(w,TARGET+28000)
        self.assertEqual(get(c,ADAPT_PREFIX+':live:1m')['received'],2); self.assertEqual(a.save.call_count,2)
    def test_marker_is_not_proof_of_history(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET)
        c.history[history_key(SYMS[1],'1m')].pop()
        w=Worker(c,SYMS,adaptive_close=True); tick(w,TARGET+1000)
        self.assertNotIn(snapshot_key('1m'),c.data)
        put(c,SYMS[1],TARGET); tick(w,TARGET+2000)
        self.assertEqual(get(c,ADAPT_PREFIX+':live:1m')['received'],2)
    def test_future_marker_not_ready(self):
        c=ready(); put(c,SYMS[0],TARGET+STEP); w=Worker(c,SYMS[:1],adaptive_close=True)
        tick(w,TARGET+500); self.assertNotIn(snapshot_key('1m'),c.data)
        tick(w,TARGET+8000); self.assertEqual(get(c,snapshot_key('1m'))['close_ms'],TARGET)
    def test_source_change_invalidates_cache(self):
        c=ready(); put(c,SYMS[0],TARGET); w=Worker(c,SYMS[:1],adaptive_close=True)
        tick(w,TARGET+1000); self.assertTrue(w.parsed_cache)
        d=get(c,STATUS_KEY); d['service_id']='B'; c.data[STATUS_KEY]=json.dumps(d)
        put(c,SYMS[0],TARGET+STEP); tick(w,TARGET+STEP+1000)
        l=get(c,ADAPT_PREFIX+':live:1m'); self.assertEqual(l['source_id'],'B'); self.assertEqual(l['cache_hits'],0)
    def test_replay_gate(self):
        c=ready(); put(c,SYMS[0],TARGET); c.data[REPLAY_CLOCK_KEY]='replay'; w=Worker(c,SYMS[:1],adaptive_close=True)
        tick(w,TARGET+1000); self.assertNotIn(snapshot_key('1m'),c.data); self.assertEqual(c.reads,0)
    def test_fixed_mode_preserved(self):
        c=ready(); put(c,SYMS[0],TARGET); w=Worker(c,SYMS[:1],adaptive_close=False)
        tick(w,TARGET+1000); self.assertNotEqual(get(c,snapshot_key('1m'))['close_ms'],TARGET)
        tick(w,TARGET+8000); self.assertEqual(get(c,ADAPT_PREFIX+':live:1m')['readiness_mode'],'FIXED')
    def test_cache_exact_rolling_and_historical_correction(self):
        c=ready(); put(c,SYMS[0],TARGET); w=Worker(c,SYMS[:1],adaptive_close=True,exhaustion=True)
        tick(w,TARGET+1000); put(c,SYMS[0],TARGET+STEP); raw=c.history[history_key(SYMS[0],'1m')]; raw[200]=json.dumps(dict(json.loads(raw[200]),volume=999))
        tick(w,TARGET+STEP+1000); l=get(c,ADAPT_PREFIX+':live:1m'); self.assertEqual(l['cache_hits'],398); self.assertEqual(l['cache_misses'],2)
        bars=closed_suffix(raw,SYMS[0],'1m',TARGET+STEP); self.assertEqual(get(c,snapshot_key('1m'))['rows'][0],summarize(SYMS[0],'1m',bars))
        self.assertEqual(get(c,exhaustion_key('1m'))['events'],sorted(scan_bars(SYMS[0],'1m',bars)['events'],key=lambda e:(-e['confirmed_ms'],e['event_id'])))
    def test_cache_rejects_conflict_and_gap_and_isolation(self):
        raw=[json.dumps(bar(i)) for i in range(100,500)]; cache={}; counters={}
        a=closed_suffix(raw,'BTCUSDT','1m',TARGET,parsed_cache=cache,counters=counters); a[-1]['close']=9999
        self.assertEqual(closed_suffix(raw,'BTCUSDT','1m',TARGET,parsed_cache=cache),closed_suffix(raw,'BTCUSDT','1m',TARGET))
        for modified in (raw[:-1],raw+[json.dumps(bar(499,102))],raw[:250]+raw[251:]):
            self.assertEqual(closed_suffix(modified,'BTCUSDT','1m',TARGET,parsed_cache=cache),closed_suffix(modified,'BTCUSDT','1m',TARGET))
    def test_bundle_exact_wilder_and_seeds(self):
        rng=random.Random(52)
        for values in ([100.]*400,list(range(1,401)),list(range(401,1,-1)),[100+rng.random()*10 for _ in range(401)], [1.,2.,3.]):
            for window in (values,values[1:]):
                series,states=wilder_bundle(window,include_states=True)
                for p in PERIODS:
                    self.assertEqual(series[p],wilder(window,p)); self.assertEqual(states[p],wilder_states(window,p))
    def test_exact_evidence_on_rolling_windows(self):
        rng=random.Random(0); prices=[]; price=100.
        for _ in range(402):
            price*=1+rng.uniform(-.009,.009); prices.append(price)
        raw=[json.dumps(bar(i,p)) for i,p in enumerate(prices)]; cache={}; seen=0
        for n in (400,401,402):
            bars=closed_suffix(raw[n-400:n],'BTCUSDT','1m',n*STEP,parsed_cache=cache)
            s,st=wilder_bundle([b['close'] for b in bars],include_states=True)
            before=scan_bars('BTCUSDT','1m',bars,True); after=scan_bars('BTCUSDT','1m',bars,True,series_by_period=s,states_by_period=st)
            seen+=len(before['events']); self.assertEqual(before,after)
        self.assertGreater(seen,0)
    def test_latency_excludes_bootstrap_and_retry(self):
        c=ready(); w=Worker(c,SYMS[:1],adaptive_close=True)
        for n in range(3):
            target=TARGET+n*STEP; put(c,SYMS[0],target); tick(w,target+1000+n*500)
        stats=get(c,ADAPT_PREFIX+':latency:1m'); self.assertEqual(stats['lag_ms'],dict(n=2,p50=1500,p95=2000,p99=2000,max=2000)); self.assertEqual(stats['full_count'],2)
        self.assertEqual(latency_stats([])['n'],0)

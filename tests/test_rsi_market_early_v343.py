import json
import unittest
from unittest.mock import Mock, patch
from engine.live.data.rsi_market_service import Worker, EARLY_PREFIX, symbol_key
from engine.live.data.rsi_market_core import snapshot_key
from engine.live.data.rsi_market_exhaustion import exhaustion_key
from engine.live.data.redis_market_data_protocol import history_key,last_closed_key,STATUS_KEY,REPLAY_CLOCK_KEY
from test_rsi_market_adaptive_v342 import put,tick,TARGET,STEP,SYMS
from test_rsi_market_performance_v341 import ready,get

class EarlyTests(unittest.TestCase):
    def worker(self,c,**kw): return Worker(c,SYMS,adaptive_close=True,symbol_early=True,exhaustion=True,**kw)
    def test_symbol_before_market_and_no_double_read(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP)
        w=self.worker(c); tick(w,TARGET+500)
        a=get(c,symbol_key(SYMS[0])); self.assertEqual(a['close_ms'],TARGET); self.assertEqual(a['lag_ms'],500)
        self.assertNotIn(symbol_key(SYMS[1]),c.data); self.assertNotIn(snapshot_key('1m'),c.data); self.assertEqual(c.reads,1)
        tick(w,TARGET+1000); self.assertEqual(c.reads,1)
        put(c,SYMS[1],TARGET); tick(w,TARGET+3500)
        l=get(c,EARLY_PREFIX+':live:1m'); self.assertEqual(l['received'],2); self.assertEqual(l['symbol_published'],2); self.assertEqual(l['first_symbol_lag_ms'],500); self.assertEqual(l['lag_ms'],3500); self.assertEqual(c.reads,2)
        self.assertEqual(get(c,symbol_key(SYMS[0])),a)
    def test_global_and_research_exact_same_captured_input(self):
        a=ready(symbols=2); b=ready(symbols=2)
        for c in (a,b):
            for sym in SYMS: put(c,sym,TARGET)
        r1=Mock(); r2=Mock(); r1.save.return_value=0; r2.save.return_value=0; w1=self.worker(a,registry=r1); w2=Worker(b,SYMS,adaptive_close=True,exhaustion=True,registry=r2)
        tick(w1,TARGET+1000); tick(w2,TARGET+1000)
        for key in (snapshot_key('1m'),exhaustion_key('1m')): self.assertEqual(get(a,key),get(b,key))
        self.assertEqual(r1.save.call_args,r2.save.call_args); self.assertEqual(w1.failed,0); self.assertEqual(w2.failed,0)
    def test_marker_not_proof_of_history_and_correction(self):
        c=ready(symbols=2); [put(c,s,TARGET) for s in SYMS]; w=self.worker(c)
        c.history[history_key(SYMS[1],'1m')].pop()
        tick(w,TARGET+500); self.assertNotIn(symbol_key(SYMS[1]),c.data)
        put(c,SYMS[1],TARGET); k=history_key(SYMS[1],'1m'); bar=json.loads(c.history[k][-1]); bar['volume']=987; c.history[k][-1]=json.dumps(bar)
        tick(w,TARGET+1000); self.assertNotIn(symbol_key(SYMS[1]),c.data)
        c.data[last_closed_key(SYMS[1],'1m')]=c.history[k][-1]; tick(w,TARGET+1500); self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['received'],2)
    def test_future_marker_waits_then_history_fallback(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET+STEP); w=self.worker(c)
        tick(w,TARGET+500); self.assertNotIn(symbol_key(SYMS[1]),c.data)
        tick(w,TARGET+8000); b=get(c,symbol_key(SYMS[1])); self.assertEqual(b['close_ms'],TARGET); self.assertEqual(b['readiness_mode'],'HISTORY_TIMEOUT'); self.assertIsNone(b['after_marker_ms'])
        self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['readiness_mode'],'TIMEOUT')
    def test_partial_and_retry(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP); w=self.worker(c)
        tick(w,TARGET+500); tick(w,TARGET+8000); self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['received'],1)
        put(c,SYMS[1],TARGET); tick(w,TARGET+28000); self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['received'],2)
        self.assertEqual(get(c,EARLY_PREFIX+':latency:1m')['lag_ms']['n'],0)
    def test_replay_in_middle_of_read(self):
        c=ready(symbols=2); [put(c,s,TARGET) for s in SYMS]; w=self.worker(c); orig=c.pipeline
        def pipe(*args,**kwargs):
            p=orig(*args,**kwargs); execute=p.execute
            def interrupted(): c.data[REPLAY_CLOCK_KEY]='x'; return execute()
            p.execute=interrupted; return p
        c.pipeline=pipe; tick(w,TARGET+500)
        self.assertNotIn(symbol_key(SYMS[0]),c.data); self.assertNotIn(snapshot_key('1m'),c.data)
        self.assertEqual(get(c,EARLY_PREFIX+':health')['phase'],'REPLAY_BLOCKED')
    def test_source_change_invalidates_partial_capture(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP); w=self.worker(c)
        tick(w,TARGET+500); old=get(c,symbol_key(SYMS[0])); d=get(c,STATUS_KEY); d['service_id']='B'; c.data[STATUS_KEY]=json.dumps(d)
        put(c,SYMS[1],TARGET); tick(w,TARGET+1000)
        a=get(c,symbol_key(SYMS[0])); self.assertEqual(a['source_id'],'B'); self.assertNotEqual(a['early_epoch'],old['early_epoch']); self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['cache_hits'],0)
    def test_replay_resume_invalidates_epoch(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP); w=self.worker(c)
        tick(w,TARGET+500); old=get(c,symbol_key(SYMS[0])); c.data[REPLAY_CLOCK_KEY]='x'; tick(w,TARGET+1000)
        self.assertNotEqual(get(c,EARLY_PREFIX+':health')['early_epoch'],old['early_epoch']); c.data.pop(REPLAY_CLOCK_KEY)
        put(c,SYMS[1],TARGET); tick(w,TARGET+1500); self.assertNotEqual(get(c,symbol_key(SYMS[0]))['early_epoch'],old['early_epoch'])
    def test_fallback_mode_keeps_legacy_barrier(self):
        c=ready(symbols=2); put(c,SYMS[0],TARGET); put(c,SYMS[1],TARGET-STEP)
        w=Worker(c,SYMS,adaptive_close=True,symbol_early=False,exhaustion=True); tick(w,TARGET+500)
        self.assertEqual(c.reads,0); self.assertNotIn(symbol_key(SYMS[0]),c.data)
        put(c,SYMS[1],TARGET); tick(w,TARGET+1000); self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['received'],2)
    def test_exact_rolling_cache_and_new_event_classification(self):
        c=ready(symbols=2); w=self.worker(c)
        for target in (TARGET,TARGET+STEP):
            for sym in SYMS: put(c,sym,target)
            tick(w,target+500)
        l=get(c,EARLY_PREFIX+':live:1m'); self.assertEqual(l['cache_hits'],798); self.assertEqual(l['cache_misses'],2)
        for sym in SYMS:
            a=get(c,symbol_key(sym)); self.assertEqual(a['new_events'],[e for e in a['events'] if e['confirmed_ms']==TARGET+STEP]); self.assertTrue(all(e['confirmed_ms']<=TARGET+STEP for e in a['events']))

    def test_nonempty_divergence_evidence_and_staggered_290(self):
        import random
        from test_rsi_market_v1 import bar
        symbols=['S%03d'%i for i in range(290)]; c=ready(symbols=290); ref=ready(symbols=290)
        rng=random.Random(0)
        for sym in symbols:
            price=100.; raw=[]
            for i in range(100,500):
                price*=1+rng.uniform(-.009,.009); raw.append(json.dumps(bar(i,price,s=sym)))
            for client in (c,ref): client.history[history_key(sym,'1m')]=raw
            ref.data[last_closed_key(sym,'1m')]=raw[-1]
        a=Mock(); b=Mock(); a.save.return_value=0; b.save.return_value=0
        w=Worker(c,symbols,adaptive_close=True,symbol_early=True,exhaustion=True,registry=a)
        baseline=Worker(ref,symbols,adaptive_close=True,exhaustion=True,registry=b)
        for i,offset in enumerate((500,1500,3500)):
            for sym in symbols[i*100:(i+1)*100]: c.data[last_closed_key(sym,'1m')]=c.history[history_key(sym,'1m')][-1]
            tick(w,TARGET+offset)
            self.assertEqual(c.reads,min((i+1)*100,290))
            if i<2: self.assertNotIn(snapshot_key('1m'),c.data)
        tick(baseline,TARGET+3500)
        self.assertEqual(get(c,exhaustion_key('1m')),get(ref,exhaustion_key('1m')))
        self.assertGreater(len(get(c,exhaustion_key('1m'))['events']),0)
        # capture exact same research payload including evidence and Wilder seeds
        self.assertEqual(a.save.call_args,b.save.call_args)
        self.assertEqual(w.failed,0); self.assertEqual(baseline.failed,0)
        self.assertEqual(get(c,EARLY_PREFIX+':live:1m')['symbol_lag_ms']['n'],290)

if __name__=='__main__': unittest.main()

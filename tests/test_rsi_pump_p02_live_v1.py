import json,unittest
from unittest.mock import patch
import numpy as np
from engine.live.data.rsi_pump_p02_live_v1 import *
from engine.live.data.rsi_market_service import Worker,symbol_key,EARLY_PREFIX
from engine.live.data.rsi_market_core import snapshot_key
from engine.live.data.rsi_market_exhaustion import exhaustion_key
from engine.live.data.redis_market_data_protocol import REPLAY_CLOCK_KEY
from test_rsi_market_adaptive_v342 import put,tick,TARGET,SYMS
from test_rsi_market_performance_v341 import ready,get
from dashboard.views.rsi_pump_p02_live_view import make_chart

def fixture():
    c=np.r_[np.full(400,100.),103,105,102,104,111,106,105,104,103,102,101]
    r=np.r_[np.full(400,50.),86,97,65,72,83,70,61,55,50,45,40]
    bars=[dict(timestamp=i*STEP,open=float(v),high=float(v+.1),low=float(v-.1),close=float(v),volume=1.,quote_volume=float(v)) for i,v in enumerate(c)]
    return bars,list(r)

class P02Tests(unittest.TestCase):
    def test_profile_baseline_parity(self):
        b,r=fixture();t=len(b)*STEP;out=scan_profile('X',b,r,t);self.assertEqual(out['status'],'OK');self.assertEqual(len(out['events']),1);e=out['events'][0];self.assertEqual(e['close_ms'],405*STEP);self.assertEqual(e['evidence'][-1]['timestamp'],e['close_ms']);self.assertEqual(e['age_bars'],6)
        grid=np.array([[x['open'],x['high'],x['low'],x['close'],x['volume'],x['quote_volume'],v] for x,v in zip(b,r)])
        expected=[x for x in scan(grid,np.arange(1,len(b)+1)*STEP,1) if matches(x)]
        for k,v in expected[0].items(): self.assertEqual(e[k],v)
    def test_future_independence_and_chart(self):
        b,r=fixture();e=scan_profile('X',b,r,len(b)*STEP)['events'][0];a=scan_profile('X',b[:405],r[:405],405*STEP)['events'][0];self.assertEqual(a['evidence'],e['evidence']);self.assertEqual(a['event_id'],e['event_id']);f=make_chart(e);self.assertEqual(max(f.data[0].x).timestamp()*1000,e['close_ms'])
    def test_low_rsi_and_height(self):
        b,r=fixture();r[401]=94;self.assertEqual(scan_profile('X',b,r,len(b)*STEP)['events'],[])
        b,r=fixture();b[404].update(open=105.1,high=105.2,low=105.,close=105.1);self.assertEqual(scan_profile('X',b,r,len(b)*STEP)['events'],[])
    def test_missing_and_gap(self):
        b,r=fixture();self.assertEqual(scan_profile('X',b[:100],r[:100],100*STEP)['status'],'INSUFFICIENT_HISTORY');b[20]['quote_volume']=None;self.assertEqual(scan_profile('X',b,r,len(b)*STEP)['status'],'MISSING_QUOTE_VOLUME');b,r=fixture();b[20]['timestamp']+=STEP;self.assertEqual(scan_profile('X',b,r,len(b)*STEP)['status'],'GAP')
    def test_dedup_before_recent(self):
        b,r=fixture();e=scan_profile('X',b,r,len(b)*STEP)['events'][0];z=dict(e);z['close_ms']=len(b)*STEP;z['h2_i']=len(b)-1;z['h2_ms']=len(b)*STEP
        # Earlier eligible formation outside the visible window suppresses a later duplicate.
        first=dict(e,close_ms=(len(b)-RECENT-1)*STEP)
        with patch('engine.live.data.rsi_pump_p02_live_v1.scan',return_value=[first,z]):self.assertEqual(scan_profile('X',b,r,len(b)*STEP)['events'],[])
    def test_worker_no_extra_history_reads(self):
        a,b=ready(symbols=2),ready(symbols=2)
        for c in (a,b):
            for s in SYMS:put(c,s,TARGET)
        x=Worker(a,SYMS,adaptive_close=True,symbol_early=True,exhaustion=True,pump_p02=True);y=Worker(b,SYMS,adaptive_close=True,symbol_early=True,exhaustion=True)
        tick(x,TARGET+1000);tick(y,TARGET+1000);self.assertEqual(a.reads,b.reads);self.assertEqual(get(a,snapshot_key('1m')),get(b,snapshot_key('1m')));self.assertEqual(get(a,exhaustion_key('1m')),get(b,exhaustion_key('1m')));self.assertEqual(get(a,KEY)['expected'],2);self.assertTrue(get(a,KEY)['bootstrap']);self.assertIn('pump_p02',get(a,symbol_key(SYMS[0])));self.assertNotIn(KEY,b.data)
    def test_worker_error_isolated(self):
        a=ready(symbols=1);put(a,SYMS[0],TARGET);x=Worker(a,SYMS[:1],adaptive_close=True,symbol_early=True,exhaustion=True,pump_p02=True)
        with patch('engine.live.data.rsi_pump_p02_live_v1.scan_profile',side_effect=ValueError('test')),self.assertLogs('rsi-market',level='ERROR'):tick(x,TARGET+1000)
        self.assertIn(exhaustion_key('1m'),a.data);self.assertEqual(get(a,KEY)['counts']['ERROR'],1)
    def test_freshness_and_replay(self):
        a=ready(symbols=1);put(a,SYMS[0],TARGET);x=Worker(a,SYMS[:1],adaptive_close=True,symbol_early=True,pump_p02=True);now=TARGET+1000;tick(x,now);s=get(a,KEY);h=get(a,EARLY_PREFIX+':health');p=dict(phase='READY',running=True,service_id='A');self.assertTrue(fresh(s,h,p,'1',None,now));self.assertFalse(fresh(s,h,p,'1','replay',now));self.assertFalse(fresh(s,dict(h,run_id='other'),p,'1',None,now));self.assertFalse(fresh(s,h,p,'1',None,now+STEP));self.assertFalse(fresh(s,h,p,None,None,now))
if __name__=='__main__':unittest.main()

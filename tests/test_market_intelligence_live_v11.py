import json, tempfile, unittest
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF, MIN
from engine.live.data.market_intelligence_live_v11 import boundary, parse_candles, ready, rolling_btc, snapshot, run_frame, Store, Rest

def raw(tf,t,n=72,delta=1.):
    step=TF[tf]*MIN
    return [json.dumps(dict(timestamp=t-(n-i)*step,close_timestamp=t-(n-i-1)*step-1,open=100+i*delta,high=101+i*delta,low=99+i*delta,close=100+i*delta,volume=10,quoteVolume=1000+i)) for i in range(n)]
class Pipeline:
    def __init__(self,d):self.d=d;self.keys=[]
    def lrange(self,k,start,end):self.keys.append((k,start))
    def execute(self):return [self.d.get(k,[])[a:] for k,a in self.keys]
class Redis:
    def __init__(self,d):self.d=d
    def pipeline(self,transaction=False):return Pipeline(self.d)
class LiveTests(unittest.TestCase):
    def setUp(self):self.now=int(pd.Timestamp('2026-12-15T12:00:00Z').timestamp()*1000)
    def test_week_monday(self):self.assertEqual(pd.Timestamp(boundary(self.now,'7D'),unit='ms',tz='UTC').dayofweek,0)
    def test_future_excluded(self):
        t=boundary(self.now,'5m');a=parse_candles(raw('5m',t+5*MIN), '5m',t);self.assertEqual(a.index.max(),t)
    def test_gap_and_conflict(self):
        t=boundary(self.now,'5m');r=raw('5m',t);self.assertFalse(ready(parse_candles(r[:-3]+r[-2:],'5m',t),'5m',t));z=json.loads(r[-1]);z['volume']=999;self.assertNotIn(t,parse_candles(r+[z],'5m',t).index)
    def test_rolling_exact_hourly(self):
        t=boundary(self.now,'1h');b=parse_candles(raw('1h',t,200),'1h',t);r=rolling_btc(b,t+12*MIN);self.assertEqual(r['btc_rolling_close_ms'],t);self.assertAlmostEqual(r['btc_return_7d'],100*(299/131-1));self.assertIsNone(rolling_btc(b.drop(t-60*MIN),t)['btc_return_24h'])
    def test_all_frames_and_coverage(self):
        for tf in TF:
            t=boundary(self.now,tf);b=parse_candles(raw(tf,t),'%s'%tf,t);h=parse_candles(raw('1h',boundary(t,'1h'),200),'1h',t)
            r=snapshot({'BTCUSDT':b,'AUSDT':b},b,h,['BTCUSDT','AUSDT'],tf,t,{},95);self.assertEqual(r['breadth'],100);self.assertEqual(len(r['series']),24);self.assertEqual(r['coverage_pct'],100);json.dumps(r,allow_nan=False)
            r=snapshot({'BTCUSDT':b},b,h,['BTCUSDT','AUSDT'],tf,t,{},95);self.assertIsNone(r['breadth']);self.assertEqual(r['coverage_pct'],50)
    def test_aggregation_fallback(self):
        t=boundary(self.now,'30m');d={f'market-data:v1:history:{s}:5m':raw('5m',t,300,.01) for s in ['BTCUSDT','AUSDT']};d['market-data:v1:history:BTCUSDT:1h']=raw('1h',boundary(t,'1h'),200,.01)
        r=run_frame(Redis(d),Rest(False),['BTCUSDT','AUSDT'],'30m',t,95);self.assertEqual(r['source_counts']['redis_aggregated'],2);self.assertEqual(r['coverage_pct'],100)
    def test_store_no_stale_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'db.sqlite');s.save(dict(tf='5m',close_ms=123,coverage_pct=100));self.assertEqual(s.latest('5m',123)['coverage_pct'],100);self.assertIsNone(s.latest('5m',124));s.db.close()
if __name__=='__main__':unittest.main()

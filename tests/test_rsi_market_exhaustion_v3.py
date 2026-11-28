import json
import unittest
from engine.live.data.rsi_market_exhaustion import *
from engine.live.data.rsi_market_core import closed_suffix, snapshot_key
from engine.live.data.rsi_market_service import Worker
from engine.live.data.redis_market_data_protocol import history_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from test_rsi_market_v1 import FakeRedis, bar, STEP


def fixture(peaks, upper=True, n=120):
    # Explicit RSI fixtures isolate structural geometry from oscillator calculation.
    rsi=[50.0]*n
    bars=[dict(timestamp=i*STEP,open=100.,high=101.,low=99.,close=100.,volume=1.,quote_volume=100.) for i in range(n)]
    for i,v,price in peaks:
        rsi[i]=v
        if upper: bars[i]['high']=price
        else: bars[i]['low']=price
    return bars,rsi


def detect(peaks, upper=True, n=120):
    bars,rsi=fixture(peaks,upper,n)
    return detect_series('BTCUSDT','1m',6,bars,rsi)


class ExhaustionTests(unittest.TestCase):
    def test_bearish(self):
        e=detect([(90,91,103),(102,85,106)])[0]
        self.assertEqual(e['kind'],'BEARISH_DIVERGENCE')
        self.assertEqual(e['confirmed_ms'],105*STEP)
        self.assertEqual(e['age_bars'],15)
        self.assertEqual(e['rsi_change'],-6)
    def test_bullish(self):
        e=detect([(90,8,97),(102,14,94)],False)[0]
        self.assertEqual(e['kind'],'BULLISH_DIVERGENCE')
        self.assertLess(e['price_change_pct'],0)
    def test_plateaus(self):
        up=detect([(90,88,103),(100,89,105),(110,87,107)])
        down=detect([(90,12,97),(100,11,95),(110,13,93)],False)
        self.assertEqual([e['kind'] for e in up],['UPPER_PLATEAU'])
        self.assertEqual([e['kind'] for e in down],['LOWER_PLATEAU'])
    def test_no_confirmation_in_future(self):
        bars,rsi=fixture([(90,91,103),(102,85,106)])
        self.assertFalse(detect_series('BTCUSDT','1m',6,bars[:104],rsi[:104]))
        e=detect_series('BTCUSDT','1m',6,bars[:105],rsi[:105])[0]
        self.assertEqual(e['confirmed_ms'],105*STEP)
        # Later bars can never change the anchor or confirmation of this candidate.
        bars[110]['high']=150; rsi[110]=96
        later=detect_series('BTCUSDT','1m',6,bars,rsi)
        same=next(x for x in later if x['event_id']==e['event_id'])
        self.assertEqual(same['anchors'],e['anchors'])
        self.assertEqual(same['confirmed_ms'],e['confirmed_ms'])
    def test_price_alignment_and_ties(self):
        bars,rsi=fixture([(90,91,103),(102,85,106)])
        bars[103]['high']=108; bars[104]['high']=108
        e=detect_series('BTCUSDT','1m',6,bars,rsi)[0]
        self.assertEqual(e['anchors'][-1]['price_close_ms'],104*STEP)
        self.assertLessEqual(e['anchors'][-1]['price_close_ms'],e['confirmed_ms'])
    def test_no_false_structure(self):
        for peaks in [[(90,91,106),(102,85,103)],[(90,91,103),(102,89,106)],[(90,91,103),(94,85,106)],[(90,91,103),(102,85,103.01)],[(70,91,103),(108,85,106)]]:
            self.assertFalse(detect(peaks),peaks)
    def test_threshold_filter(self):
        e=detect([(90,91,103),(102,82,106)])[0]
        self.assertTrue(matches(e,6,15,85,24))
        self.assertFalse(matches(e,6,15,85,24,True))
        self.assertFalse(matches(e,6,15,95,24))
        self.assertFalse(matches(e,14,15,85,24))
        self.assertFalse(matches(e,6,15,85,15))
        p=detect([(90,88,103),(100,89,105),(110,87,107)])[0]
        self.assertFalse(matches(p,6,15,88,24))
    def test_missing_warmup_and_gaps(self):
        bars,rsi=fixture([(90,91,103),(102,85,106)])
        self.assertFalse(detect_series('BTCUSDT','1m',6,bars[:50],rsi[:50]))
        del bars[55]; del rsi[55]
        with self.assertRaises(ValueError): detect_series('BTCUSDT','1m',6,bars,rsi)
        self.assertEqual(scan_bars('BTCUSDT','1m',bars[:30])['eligible'],[])
    def test_coverage_and_real_wilder(self):
        raw=[bar(i,100+i*.1) for i in range(200)]
        bars=closed_suffix(raw,'BTCUSDT','1m',200*STEP)
        scan=scan_bars('BTCUSDT','1m',bars)
        self.assertEqual(scan['eligible'],list(PERIODS)); self.assertEqual(scan['events'],[])
        s=build_snapshot('1m',200*STEP,'id',2,{'BTCUSDT':scan},200*STEP+8000)
        self.assertEqual(s['expected'],2); self.assertEqual(s['eligible']['6'],1)
    def test_worker_integration_no_extra_reads(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='test',symbols=2)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i,100+i*.1) for i in range(200)]
        w=Worker(c,['BTCUSDT','ETHUSDT'],exhaustion=True); now=200*STEP+8000
        w.tick(now); snap=json.loads(c.data[exhaustion_key('1m')]); self.assertEqual(c.reads,2); self.assertEqual(snap['eligible']['6'],1)
        self.assertEqual(json.loads(c.data[snapshot_key('1m')])['received'],1)
        c.history[history_key('ETHUSDT','1m')]=[bar(i,100+i*.1,s='ETHUSDT') for i in range(200)]
        w.tick(now+20000); self.assertEqual(c.reads,3); self.assertEqual(json.loads(c.data[exhaustion_key('1m')])['eligible']['21'],2)
        w.tick(now+21000); self.assertEqual(c.reads,3)
        c.data[REPLAY_CLOCK_KEY]='replay'; w.tick(now+60000); self.assertEqual(c.reads,3)
    def test_recent_limit(self):
        self.assertFalse(detect([(60,91,103),(74,85,106)]))
    def test_period_history(self):
        bars,_=fixture([],n=minimum_bars(6))
        self.assertEqual(scan_bars('BTCUSDT','1m',bars)['eligible'],[6])

if __name__=='__main__': unittest.main()

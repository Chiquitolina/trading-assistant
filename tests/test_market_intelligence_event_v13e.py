import unittest
import pandas as pd
from engine.live.data.event_performance_v13e import measure,formation_candles,MIN

T=1800000000000

def bars():
    return pd.DataFrame([dict(close_ms=T+i*MIN,open=100,high=105 if i>1 else 200,low=97 if i>1 else 1,close=102,volume=1,quote_volume=100) for i in range(1,20)])

def event(side='BULLISH',origin='RECONSTRUCTED'):
    return dict(side=side,origin=origin,available_ms=T,recorded_ms=T+3*MIN,confirmation_ms=T,tf='5m',points=[dict(close_ms=T+5*MIN),dict(close_ms=T+10*MIN)])

class EventPerformanceTests(unittest.TestCase):
    def test_long_short_and_excludes_pre_entry(self):
        for side,expected in [('BULLISH',(2,5,-3)),('BEARISH',(-2,3,-5))]:
            r=measure(bars(),event(side),T+10*MIN,horizons=(5,));self.assertEqual(r['entry_ms'],T+MIN)
            row=r['rows'][0];self.assertEqual(row['state'],'OK')
            for k,v in zip(('return_pct','mfe_pct','mae_pct'),expected):self.assertAlmostEqual(row[k],v)
    def test_no_future_cutoff(self):
        r=measure(bars(),event(),T+5*MIN,horizons=(5,));self.assertEqual(r['rows'][0]['state'],'PENDING');self.assertIsNone(r['rows'][0]['mfe_pct'])
    def test_gap_not_filled(self):
        b=bars();b=b[b.close_ms!=T+3*MIN];r=measure(b,event(),T+10*MIN,horizons=(5,));self.assertEqual(r['rows'][0]['state'],'MISSING_DATA');self.assertIsNone(r['rows'][0]['return_pct'])
    def test_replay_and_latency(self):
        r=measure(bars(),event(origin='OBSERVED_REPLAY'),T+10*MIN,30,(5,));self.assertEqual(r['decision_ms'],T+3*MIN);self.assertEqual(r['entry_ms'],T+4*MIN)
        r=measure(bars(),event(),T+10*MIN,60,(5,));self.assertEqual(r['entry_ms'],T+2*MIN)
    def test_formation_closed_only(self):
        d=formation_candles(bars(),event(),T+9*MIN);self.assertEqual(d.close.iloc[0],102);self.assertTrue(pd.isna(d.close.iloc[1]));self.assertEqual(d.high.iloc[0],200)

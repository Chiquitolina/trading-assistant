import unittest
from engine.live.data.rsi_market_core import closed_suffix, summarize, wilder
from engine.live.data.rsi_market_pump_watch_v1 import pump_windows, watch_rows


def bars(n=120):
    return [dict(timestamp=i*60000,open=100.,high=101.,low=99.,close=100.,volume=1.,quote_volume=100.) for i in range(n)]


def change(b,low,high,close):
    b.update(low=low,high=high,close=close,open=close)


class PumpWatchTests(unittest.TestCase):
    def test_ordered_peak(self):
        b=bars(); change(b[-50],90,92,91); change(b[-20],108,110,109); change(b[-1],80,85,82)
        p=pump_windows(b,[50.]*len(b))['60']
        self.assertAlmostEqual(p['peak_pct'],100*(110/90-1)); self.assertAlmostEqual(p['current_pct'],100*(82/90-1))
        self.assertEqual(p['peak_age_min'],19); self.assertEqual(p['base_price'],90)
    def test_same_candle_order_not_inferred(self):
        b=bars(); change(b[-1],1,110,100)
        p=pump_windows(b,[50.]*len(b))['60']; self.assertAlmostEqual(p['peak_pct'],100*(110/99-1))
    def test_window_and_gaps(self):
        b=bars(59); p=pump_windows(b,[50.]*len(b)); self.assertIsNone(p['60']); self.assertIsNotNone(p['30'])
        b[-3]['timestamp']-=60000; self.assertIsNone(pump_windows(b,[50.]*len(b))['30'])
    def test_rsi_max_only_since_base(self):
        b=bars(); change(b[-30],80,81,81); change(b[-10],98,110,100)
        r=[99.]*90+[50.]*30; r[-2]=95.
        self.assertEqual(pump_windows(b,r)['60']['max_rsi6'],95.)
    def test_core_closed_suffix_and_other_tf(self):
        b=bars(); raw=[dict(x,type='closed_candle',symbol='X',timeframe='1m') for x in b]
        future=dict(raw[-1],timestamp=120*60000,high=9999.)
        suffix=closed_suffix(raw+[future],'X','1m',120*60000)
        self.assertEqual(summarize('X','1m',suffix),summarize('X','1m',closed_suffix(raw,'X','1m',120*60000)))
        self.assertNotIn('pump_watch_v1',summarize('X','5m',b))
    def test_join_and_threshold(self):
        b=bars(); change(b[-50],90,92,91); change(b[-10],110,112,111)
        r=summarize('X','1m',b); snap=dict(tf='1m',source_id='a',close_ms=120*60000,rows=[r,dict(symbol='Y',price=1.)]); other=dict(tf='5m',source_id='a',close_ms=snap['close_ms'],rows=[dict(symbol='X',rsi_6=78)])
        rows,n=watch_rows(snap,{'5m':other},['1m','5m'],60,10);self.assertEqual(n,1);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['RSI 5m'],78)
        self.assertEqual(watch_rows(snap,{},['1m'],60,50)[0],[])
        for bad in [dict(other,source_id='b'),dict(other,close_ms=snap['close_ms']+1)]:
            self.assertIsNone(watch_rows(snap,{'5m':bad},['1m','5m'],60,10)[0][0]['RSI 5m'])
    def test_rsi_filter_and_period(self):
        b=bars();change(b[-50],90,92,91);change(b[-10],110,112,111);r=summarize('X','1m',b);r['pump_watch_v1']['60']['max_rsi6']=94
        snap=dict(tf='1m',source_id='a',close_ms=120*60000,rows=[r]); self.assertEqual(watch_rows(snap,{},['1m'],60,10,6,95)[0],[])
        self.assertEqual(watch_rows(snap,{},['1m'],60,10,14,90)[0][0]['RSI 1m'],r['rsi_14'])

if __name__=='__main__': unittest.main()

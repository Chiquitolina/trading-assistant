import copy
import unittest
from engine.live.data.rsi_market_core import summarize,closed_suffix
from engine.live.data.rsi_market_pump_watch_v1 import pump_windows
from engine.live.data.rsi_market_pump_watch_v11 import dump_windows,directional_rows


def bars(n=120):
    return [dict(timestamp=i*60000,open=100.,high=101.,low=99.,close=100.,volume=1.,quote_volume=100.) for i in range(n)]


def change(b,low,high,close):
    b.update(low=low,high=high,close=close,open=close)


def fixture():
    b=bars();change(b[-50],119,120,119);change(b[-20],80,82,81);change(b[-1],90,92,91)
    r=summarize('X','1m',b); r['dump_watch_v11']['60']['min_rsi6']=4
    r['pump_watch_v1']['60']['max_rsi6']=96
    return b,dict(tf='1m',source_id='a',close_ms=120*60000,rows=[r,dict(symbol='Y',price=1.)])


class WatchV11Tests(unittest.TestCase):
    def test_ordered_dump_and_rebound(self):
        b,s=fixture();d=dump_windows(b,[50.]*120)['60']
        self.assertAlmostEqual(d['peak_pct'],100*(1-80/120));self.assertAlmostEqual(d['current_pct'],100*(1-91/120));self.assertAlmostEqual(d['pullback_pct'],100*(91/80-1));self.assertEqual(d['peak_age_min'],19)
    def test_same_bar_and_reverse_not_counted(self):
        b=bars();change(b[-1],1,1000,100)
        d=dump_windows(b,[50.]*120)['60']; self.assertEqual(d['base_price'],101); self.assertAlmostEqual(d['peak_pct'],100*(1-1/101))
        b=bars();change(b[-60],1,2,1.5);change(b[-1],1000,1001,1000)
        self.assertLess(dump_windows(b,[50.]*120)['60']['peak_pct'],3)
    def test_gap_and_warmup(self):
        b=bars(59);self.assertIsNone(dump_windows(b,[50.]*59)['60']);b[-3]['timestamp']-=60000;self.assertIsNone(dump_windows(b,[50.]*59)['30'])
        self.assertIsNone(dump_windows(b,[50.])['15'])
    def test_filters_and_no_mutation(self):
        _,s=fixture();before=copy.deepcopy(s)
        def rows(**kw):return directional_rows(s,{},['1m'],60,10,direction='DUMP',**kw)
        self.assertEqual(rows()[1],1); self.assertEqual(len(rows(extreme=5,max_age=19,max_correction=14)[0]),1)
        self.assertEqual(rows(extreme=3)[0],[]);self.assertEqual(rows(max_age=18)[0],[]);self.assertEqual(rows(max_correction=13)[0],[]);self.assertEqual(s,before)
    def test_p02_exact_close_and_coverage(self):
        _,s=fixture();p=dict(source_id='a',close_ms=s['close_ms'],bootstrap=False,eligible=2,expected=2,events=[dict(symbol='X',age_bars=5),dict(symbol='X',age_bars=2)])
        def status(p):return directional_rows(s,{},['1m'],60,10,p02=p)[0][0]['p02_recent']
        self.assertEqual(status(p),'2m');self.assertEqual(status(dict(p,events=[])),'No');self.assertEqual(status(dict(p,events=[],eligible=1)),'—');self.assertEqual(status(dict(p,bootstrap=True)),'—');self.assertEqual(status(dict(p,close_ms=p['close_ms']+60000)),'—');self.assertEqual(status(dict(p,source_id='b')),'—')
    def test_mtf_no_future_and_backward_compatibility(self):
        _,s=fixture();s['rows'][0].pop('dump_watch_v11');other=dict(tf='5m',source_id='a',close_ms=s['close_ms']+60000,rows=[dict(symbol='X',rsi_6=55)])
        self.assertEqual(directional_rows(s,{},['1m'],60,10,direction='DUMP'),([],0));self.assertIsNone(directional_rows(s,{'5m':other},['1m','5m'],60,10)[0][0]['RSI 5m'])
    def test_core_preserves_v1_and_only_closed(self):
        b,_=fixture();r=summarize('X','1m',b,series_by_period={p:[50.]*120 for p in (6,9,14,21)})
        self.assertEqual(r['pump_watch_v1'],pump_windows(b,[50.]*120));self.assertIn('dump_watch_v11',r);self.assertNotIn('dump_watch_v11',summarize('X','5m',b))
        raw=[dict(x,type='closed_candle',symbol='X',timeframe='1m') for x in b];future=dict(raw[-1],timestamp=120*60000,low=1.)
        self.assertEqual(summarize('X','1m',closed_suffix(raw+[future],'X','1m',120*60000)),summarize('X','1m',closed_suffix(raw,'X','1m',120*60000)))
    def test_rsi_min_since_selected_base(self):
        b,_=fixture();r=[1.]*70+[50.]*50;r[-2]=4
        self.assertEqual(dump_windows(b,r)['60']['min_rsi6'],4)

if __name__=='__main__': unittest.main()

import unittest
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import *

class TestMI(unittest.TestCase):
    def sample(self,n=1000):
        t=np.arange(1,n+1)*60000;c=100+np.arange(n)/100
        return pd.DataFrame(dict(close_ms=t,open=c,high=c+1,low=c-1,close=c,volume=1.,quote_volume=100.))
    def test_complete(self):
        b=aggregate(self.sample(11),'5m');self.assertEqual(list(b.index),[300000,600000]);self.assertEqual(len(aggregate(self.sample(11).drop(index=2),'5m')),1)
    def test_no_future(self):
        d=self.sample();a=primitives(aggregate(d,'5m'),'5m');b=primitives(aggregate(d.iloc[:607],'5m'),'5m');pd.testing.assert_frame_equal(a.loc[b.index],b)
        self.assertIsNone(asof_snapshot(a.drop(index=600000),600001,'5m'))
    def test_volume(self):
        d=self.sample();d.loc[210:214,'quote_volume']=300.;p=primitives(aggregate(d,'5m'),'5m');self.assertEqual(p.loc[215*60000,'relative_volume'],3)
        d=d.drop(index=200);p=primitives(aggregate(d,'5m'),'5m');self.assertTrue(pd.isna(p.loc[215*60000,'relative_volume']))
    def test_coverage_and_ranks(self):
        i=[300000,600000];a=pd.DataFrame({'return_pct':[1.,-1.],'relative_volume':[2.,2.]},index=i);b=pd.DataFrame({'return_pct':[-1.,1.],'relative_volume':[3.,1.]},index=i)
        p=collective({'BTCUSDT':a,'X':b},{'BTCUSDT','X'});self.assertEqual(p.breadth.iloc[0],50);self.assertEqual(p.high_volume_weakness_pct.iloc[0],50);self.assertEqual(p.breadth_ex_btc.iloc[0],0)
        self.assertTrue(pd.isna(collective({'BTCUSDT':a},{'BTCUSDT','X'}).breadth.iloc[0]))
    def test_week_monday(self):
        start=int(pd.Timestamp('2026-09-07',tz='UTC').timestamp()*1000);d=self.sample(10080);d.close_ms+=start;b=aggregate(d,'7D');self.assertEqual(list(b.index),[start+10080*60000])
    def test_btc_context(self):
        d=self.sample(1500);p=btc_context(d);self.assertTrue(pd.isna(p.btc_return_24h.iloc[1439]));self.assertTrue(pd.notna(p.btc_return_24h.iloc[1440]));self.assertTrue(pd.isna(btc_context(d.drop(index=100)).btc_return_24h.iloc[-1]))
if __name__=='__main__': unittest.main()

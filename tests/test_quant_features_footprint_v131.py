import unittest
import numpy as np
import pandas as pd
from dashboard.views.quant_features_footprint_v131_chart import detail_chart,focus_window
from engine.live.data.quant_features_footprint_inventory_v131 import sample_dates,summarize

class Detail(unittest.TestCase):
    def fixture(self):
        t=np.arange(1,9)*3600000;b=np.tile([100,110,90,105,1,100,50],(8,1)).astype(float)
        row=pd.Series(dict(close_ms=t[5],base_ms=t[1],anchor_ms=t[3],valley_ms=t[4],h2_ms=t[5],direction='SHORT'))
        cov=pd.DataFrame(dict(close_ms=t,status=['RECONCILED_1PCT']*8,buy_quote=60.,sell_quote=40.,delta_quote=20.,delta_pct=20.))
        f=pd.DataFrame(dict(close_ms=t,price=100.,buy_quote=60.,sell_quote=40.));f.loc[1,['buy_quote','sell_quote']]=[600.,400.]
        return b,t,row,f,cov
    def test_focused_window_pre_and_post(self):
        b,t,r,f,c=self.fixture();self.assertEqual(focus_window(t,r,False,30,30,'h2_ms',4),(2,6));self.assertEqual(focus_window(t,r,True,30,30,'h2_ms',4),(3,7))
    def test_widths_separated_and_scale(self):
        b,t,r,f,c=self.fixture();g=detail_chart(b[:6],t[:6],r,f.iloc[:6],c.iloc[:6],12,'global',True);g.to_json()
        sell,buy=g.data[1:3];self.assertTrue(all(x<0 for x in sell.x));self.assertTrue(all(x>0 for x in buy.x));self.assertAlmostEqual(buy.x[1],.36);self.assertAlmostEqual(buy.x[0],.036);self.assertAlmostEqual(buy.base[1],1.10)
        h=detail_chart(b[:6],t[:6],r,f.iloc[:6],c.iloc[:6],12,'candle');self.assertAlmostEqual(h.data[2].x[0],.36);self.assertAlmostEqual(h.data[2].x[1],.36)
    def test_missing_and_blind(self):
        b,t,r,f,c=self.fixture();c.loc[1,'status']='MISSING_ARCHIVE';f=f.drop(1);g=detail_chart(b[:6],t[:6],r,f[f.close_ms<=t[5]],c.iloc[:6]);self.assertTrue(np.isnan(g.data[-1].y[1]));self.assertTrue(any('Sin datos' in x for x in g.layout.xaxis2.ticktext));g.to_json()
        with self.assertRaises(ValueError):detail_chart(b,t,r,f,c)
        with self.assertRaises(ValueError):detail_chart(b[:6],t[:6],r,self.fixture()[3].iloc[:6],c.iloc[:6])
        detail_chart(b,t,r,f,c,show_post=True).to_json()
    def test_inventory(self):
        total,days=sample_dates('2026-10-01','2026-11-29',3);self.assertEqual(total,60);self.assertEqual(len(days),3)
        rows=[dict(status='AVAILABLE',bytes=100),dict(status='MISSING_404',bytes=None),dict(status='AVAILABLE',bytes=200)]
        self.assertEqual(summarize(rows,total,1,days)['estimated_zip_bytes'],6000);rows[1]['status']='HTTP_ERROR';self.assertIsNone(summarize(rows,total,1,days)['estimated_zip_bytes'])
if __name__=='__main__':unittest.main()

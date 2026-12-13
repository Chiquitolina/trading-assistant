import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v3 as v3

class LuxV3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        n=145;t=np.arange(1,n+1)*v2.STEP;c=100+np.sin(np.arange(n)*np.pi/7)*2+np.arange(n)*.03
        cls.b=pd.DataFrame(dict(close_ms=t,open=c,high=c+.1,low=c-.1,close=c,volume=1.,quote_volume=100.))
        cls.d,cls.a=v2.scan(cls.b);cls.e,cls.m,cls.o=v3.study('TEST',cls.b,cls.d,cls.a)
    def test_reconcile(self):
        self.assertGreater(len(self.e),0);self.assertEqual(len(self.m),len(self.a));self.assertEqual(len(self.e),self.a.signal_ms.nunique());self.assertEqual(len(self.o),len(self.e)*len(v3.HORIZONS));self.assertTrue(self.e.event_id.is_unique)
    def test_prefix(self):
        cut=self.b.close_ms.iloc[100];e,m,o=v3.study('TEST',self.b[self.b.close_ms<=cut],self.d[self.d.asof_ms<=cut],self.a[self.a.signal_ms<=cut]);pd.testing.assert_frame_equal(e,self.e[self.e.signal_ms<=cut].reset_index(drop=True));pd.testing.assert_frame_equal(m,self.m[self.m.signal_ms<=cut].reset_index(drop=True))
    def test_focus(self):
        self.assertTrue((self.e.focus_high==self.e.event_id.map(self.m.groupby('event_id').high.max())).all());self.assertTrue((self.e.focus_first_seen_ms<=self.e.asof_ms).all());self.assertTrue((self.e.signal_close>self.e.focus_high).all())
    def test_execution(self):
        b=self.b.copy();r=v3.outcome(b,40,30);self.assertEqual(r['entry'],b.open.iloc[41]);self.assertEqual(r['exit'],b.close.iloc[41]);self.assertLess(r['net_pct'],r['gross_pct']);self.assertEqual(r['entry_ms'],b.close_ms.iloc[40]);self.assertEqual(r['exit_ms'],b.close_ms.iloc[41])
    def test_censor(self):
        self.assertEqual(v3.outcome(self.b,len(self.b)-1,30)['status'],'CENSORED');b=self.b.drop(index=41).reset_index(drop=True);self.assertEqual(v3.outcome(b,40,30)['status'],'CENSORED')
    def test_missing_activations(self):
        with self.assertRaises(ValueError):v3.study('TEST',self.b,self.d,self.a.iloc[1:])
    def test_chart(self):
        from dashboard.views.quant_features_lux_horizontal_v3_view import chart
        e=self.e.iloc[0];f=chart(self.b,e,self.m[self.m.event_id==e.event_id],post=False);self.assertTrue(all(pd.to_datetime(t.x,utc=True).max()<=v2.utc(e.signal_ms) for t in f.data))
    def test_statistics(self):
        s=v3.statistics(self.e,self.o);r=s[(s.scope=='ALL')&(s.volume_bin=='ALL')];self.assertEqual(len(r),len(v3.HORIZONS));self.assertTrue((r.n==len(self.e)).all())
if __name__=='__main__':unittest.main()

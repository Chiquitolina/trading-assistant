import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_short_v1 as sh
from engine.live.data import quant_features_lux_short_v1_matrix as mat
from engine.live.data import quant_features_lux_horizontal_v31 as v31

class ShortV1(unittest.TestCase):
    def bars(self,n=140):
        i=np.arange(n);c=100+2*np.sin(i*np.pi/7)-i*.035
        return pd.DataFrame(dict(close_ms=(i+1)*sh.STEP,open=c,high=c+.2,low=c-.2,close=c,volume=1.,quote_volume=100.))
    def test_snapshot_native_low(self):
        b=self.bars(60);q=sh.snapshot(b);z=next(x for x in q if x['family']=='RANGE_LOW_12H');self.assertEqual(z['center'],b.low.iloc[-24:].min());self.assertTrue(all(x['known_ms']<=b.close_ms.iloc[-1] for x in q))
    def test_prefix_invariance(self):
        b=self.bars();cut=int(b.close_ms.iloc[99]);a,j,_=sh.study('TESTUSDT',b,0,cut);z,k,_=sh.study('TESTUSDT',b.iloc[:100],0,cut);self.assertGreater(len(a),0);pd.testing.assert_frame_equal(a,z);pd.testing.assert_frame_equal(j,k)
        self.assertTrue((a.focus_first_seen_ms<=a.asof_ms).all());self.assertTrue((a.focus_last_seen_ms<=a.asof_ms).all());self.assertTrue((a.signal_ms-a.asof_ms==sh.STEP).all());self.assertTrue((a.signal_close<a.focus_low).all());self.assertTrue((a.pre_close>=a.focus_low).all());self.assertTrue(a.event_id.is_unique)
    def test_gap(self):
        b=self.bars().drop(index=80);e,_,_=sh.study('TESTUSDT',b,0,999*sh.STEP);self.assertFalse((e.signal_ms==82*sh.STEP).any())
    def test_short_net(self):
        self.assertAlmostEqual(sh.short_net(100,95,0,0),5);self.assertAlmostEqual(sh.short_net(100,105,0,0),-5);self.assertLess(sh.short_net(100,100),0)
    def test_post_next_open(self):
        b=self.bars();o=sh.outcome(b,40,60);self.assertEqual(o['entry'],b.open.iloc[41]);self.assertEqual(o['exit'],b.close.iloc[42]);self.assertEqual(o['entry_ms'],b.close_ms.iloc[40]);self.assertEqual(sh.outcome(b,139,60)['status'],'CENSORED')
    def test_new_rule_boundaries(self):
        e=pd.DataFrame(dict(volume_ratio=[6,6.1,20,20.1,8,8],focus_age_hours=24,behavior='OTHER',range_6h_pct=2,atr_ratio_6h=1,volume_ratio_pre_6h=1,signal_return_pct=[-3,-4,-2,-3,-4.1,-3],base_hours_3pct=[3,3,6,3,8,4],exhaustion_pre=False,failed_upcross_6h=False,compression_pre=False));q=sh.cohorts(e);self.assertEqual(list(q['SHORT_A'].index),[1,2,4,5]);self.assertEqual(list(q['SHORT_B'].index),[1,5]);self.assertEqual(list(q['SHORT_C'].index),[1,2,5])
    def test_no_rejection_before_known(self):
        b=self.bars(60);b.loc[:,'close']=100.;b.loc[:,'high']=100.2;b.loc[:,'low']=99.8;b.loc[:,'open']=100.;b.loc[0,'close']=98;b.loc[0,'low']=97;b.loc[0,'open']=98;b.loc[1,'close']=102;b.loc[1,'high']=103;b.loc[1,'open']=102
        z=dict(center=100,low=99.5,high=100.5,first=int(b.close_ms.iloc[3]));self.assertFalse(sh.behavior(b,z)['regained_resistance_pre']);self.assertFalse(sh.behavior(b,z)['failed_upcross_6h'])
    def test_order_and_gaps(self):
        b=pd.DataFrame(dict(close_ms=np.arange(1,4)*sh.STEP,open=[100,100,100],high=[104,101,104],low=[96,94,96],close=[100,96,100]));p=mat.path(b,0);a,z,amb=mat.grid(p,30);i=11;self.assertTrue(amb[i,i]);self.assertLess(a[i,i],0);self.assertGreater(z[i,i],0);b.loc[1,'open']=106;b.loc[1,'high']=108;b.loc[0,'high']=101;b.loc[0,'low']=99;p=mat.path(b,0);a,z,amb=mat.grid(p,60);self.assertLess(a[i,i],-6);self.assertEqual(a[i,i],z[i,i]);self.assertIsNone(mat.grid(mat.path(b.drop(index=1),0),60))
    def test_chart_pre(self):
        from dashboard.views.quant_features_lux_short_v1_view import chart
        b=self.bars();e,j,_=sh.study('TESTUSDT',b,0,999*sh.STEP);z=e.iloc[-1];level=j[(j.event_id==z.event_id)&(j.memory_id==z.focus_id)].iloc[0];f=chart(b,z,level,4,False,60);self.assertTrue(all(pd.to_datetime(t.x,utc=True).max()<=sh.v1.utc(int(z.signal_ms)) for t in f.data))
if __name__=='__main__':unittest.main()

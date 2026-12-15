import os, unittest
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v34b as v
from engine.live.data.quant_features_lux_horizontal_v34b_matrix import fixed_batch

class V34BTests(unittest.TestCase):
    def setUp(self):
        self.t=pd.DataFrame([dict(side='LONG',event_id=str(i),symbol=s,signal_ms=t,entry_ms=t,exit_ms=x,priority=p,net_pct=r,stress_net_pct=r-.2,month='sep') for i,(s,t,x,p,r) in enumerate([('A',0,120000,8,1),('B',0,60000,7,-1),('A',60000,180000,9,2),('C',60000,180000,6,1),('B',120000,240000,10,-.5)])])
    def test_parity(self):
        t=self.t.sort_values(['entry_ms','priority','symbol','event_id'],ascending=[True,False,True,True]);times=t.entry_ms.to_numpy(np.int64);sy=pd.factorize(t.symbol)[0].astype(np.int64);ex=t.exit_ms.to_numpy(np.int64).reshape(-1,1);r=np.stack([t.net_pct.to_numpy(),t.stress_net_pct.to_numpy()])[:,None,:]
        for slots in (1,2,3,10):
            for lev in (1,5,10):
                for compound in (True,False):
                    a=fixed_batch(times,sy,ex,r,slots,lev,compound)
                    for stress in (False,True):
                        m,*_=v.simulate(t,slots,lev,1000,stress,compound);np.testing.assert_allclose(a[int(stress),0],[m['return_pct'],m['book_drawdown_pct'],m['profit_factor'],m['executed']],atol=1e-8,equal_nan=True)
    def test_no_overlap(self):
        r,t,o,l=v.simulate(self.t,2,5);self.assertEqual(r['executed'],4);self.assertEqual(o.iloc[0].omission,'SAME_SYMBOL');self.assertAlmostEqual(t.pnl.sum(),r['end_equity']-1000)
    def test_capital_scaling(self):
        a,*_=v.simulate(self.t,2,5,1000);b,*_=v.simulate(self.t,2,5,200);self.assertAlmostEqual(a['end_equity']/5,b['end_equity'])
    def test_no_impossible_margin(self):
        with self.assertRaises(ValueError):v.simulate(self.t.assign(net_pct=-15),2,10)
    def test_duplicate_reject(self):
        with self.assertRaises(ValueError):v.simulate(pd.concat([self.t,self.t]),2,5)
    def test_not_available(self):
        with self.assertRaises(ValueError):v.select(pd.DataFrame(),['sep'],['ALL'])
    def test_union_dedup(self):
        e=pd.DataFrame({'month':['sep','sep'],'symbol':['A','B'],'event_id':['A:1','B:2'],'signal_ms':[1,2],'volume_ratio':[7.,8.],'selected_NEW_A':[True,True],'selected_NEW_B':[True,False]});q=v.select(e,['sep'],['NEW_A','NEW_B']);self.assertEqual(len(q),2)
    def test_purge(self):
        cut=int(pd.Timestamp('2026-09-16',tz='UTC').value//1000000);e=pd.DataFrame({'month':['sep','sep'],'symbol':['A','B'],'event_id':['a','b'],'signal_ms':[cut-60000,cut-240*60000],'volume_ratio':[7.,8.],'selected_NEW_B':[True,True],'sample':['OLD_1_15']*2});self.assertEqual(v.select(e,['sep'],['NEW_B'],'OLD',True,240).event_id.tolist(),['b'])
    def test_invalid_horizon(self):
        with self.assertRaises(ValueError):v.trades(pd.DataFrame(),pd.DataFrame(),2880,5.,4.25)

@unittest.skipUnless(os.getenv('UQ_V34B_TEST_DATA'),'Set UQ_V34B_TEST_DATA to the prepared real dataset')
class RealReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.m,cls.e,cls.b,cls.p,cls.s=v.load(os.environ['UQ_V34B_TEST_DATA'])
    def test_counts(self):
        self.assertEqual(len(self.e),887);self.assertEqual(len(self.b),212880);self.assertEqual(len(self.p),7096);self.assertEqual([int(self.e['selected_'+r].sum()) for r in v.ADV],[880,244,227,109,86,71,164])
    def test_reference(self):
        q=v.select(self.e,v.MONTHS,['B_RANGE_RATIO_2H_LE1']);t=v.trades(q,self.b,30,5.,4.25);a,*_=v.simulate(t,2,5);b,*_=v.simulate(t,2,5,stress=True);self.assertAlmostEqual(a['end_equity'],2831.267539331975,places=7);self.assertAlmostEqual(b['end_equity'],1922.589975,places=5);self.assertEqual(a['executed'],78)
    def test_months_and_map(self):
        q=v.select(self.e,v.MONTHS,['B_RANGE_RATIO_2H_LE1']);t=v.trades(q,self.b,30,5.,4.25);a=v.monthly(t,v.MONTHS,2,5,1000.);z=v.heatmap(q,self.b,v.MONTHS,30,2,5);np.testing.assert_allclose(z[:,0,19*20+16,0],a[a.cost=='base'].return_pct,atol=1e-8);np.testing.assert_allclose(z[:,1,19*20+16,0],a[a.cost=='stress'].return_pct,atol=1e-8)
    def test_old_new(self):
        self.assertEqual(len(v.select(self.e,v.MONTHS,['NEW_B'],'OLD')),120);self.assertEqual(len(v.select(self.e,v.MONTHS,['NEW_B'],'NEW')),102)
    def test_all_frozen(self):
        for rule,h,tp,sl,slots,lev in v.CANDIDATES.values():
            q=v.select(self.e,v.MONTHS,[rule]);t=v.trades(q,self.b,h,tp,sl);self.assertEqual(len(t),len(q));a,*_=v.simulate(t,slots,lev);self.assertTrue(np.isfinite(a['end_equity']))
if __name__=='__main__':unittest.main()

import unittest
import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_sequential_v13 as s

def sample(n=200):
    rng=np.random.default_rng(42);c=100+rng.normal(0,.1,n).cumsum()
    base=pd.DataFrame(dict(close_ms=(np.arange(n)+1)*s.MIN,open=c,high=c+.03,low=c-.03,close=c,
        volume=10.,quote_volume=1000.,valid=True,buy_quote=500.,sell_quote=500.,delta_quote=0.))
    for side in ("buy","sell"):
        for w in s.PULSES[1:]:
            base[f"{side}_peak_{w}"]=100.;base[f"{side}_peak_share_{w}"]=.5
    return base

class TestSequential(unittest.TestCase):
    def cells_fixture(self):
        f=pd.DataFrame(dict(close_ms=[s.MIN,2*s.MIN],valid=[True,False],buy_quote=[80.,np.nan],sell_quote=[20.,np.nan]))
        c=pd.DataFrame(dict(time_ms=[0,5000,s.MIN],close_ms=[s.MIN,s.MIN,2*s.MIN],side=["BUY","SELL","BUY"],quote=[80.,20.,90.],qty=[.8,.2,.9],records=[1,1,1],max_trade=[80.,20.,90.],valid=[True,True,False],price_bin=[1,1,1],vwap=[100.,100.,100.]))
        return c,f
    def test_cells_zero_only_reconciled_and_peak(self):
        c,f=self.cells_fixture();g=s.cells5_grid(c,f,0,2*s.MIN)
        self.assertEqual(len(g),24);self.assertEqual(g.buy_quote.iloc[3],0.)
        self.assertTrue(g.buy_quote.iloc[12:].isna().all())
        p=s.peak_features(g,15)
        self.assertEqual(p.buy_peak_15.iloc[0],80.)
        self.assertAlmostEqual(p.buy_peak_share_15.iloc[0],.8)
        self.assertTrue(np.isnan(p.buy_peak_15.iloc[1]))
    def test_cells_totals_and_validity_strict(self):
        c,f=self.cells_fixture();c.loc[0,"quote"]=81.;c.loc[0,"qty"]=.81
        with self.assertRaisesRegex(ValueError,"reconcile"):s.cells5_grid(c,f,0,2*s.MIN)
        c,f=self.cells_fixture();c.loc[2,"valid"]=True
        with self.assertRaisesRegex(ValueError,"validity"):s.cells5_grid(c,f,0,2*s.MIN)
    def test_prefix_and_setup_exclusion(self):
        p=sample();f=s.features(p)
        q=p.copy();q.loc[120:,"buy_quote"]=1e8
        p2=s.features(q)
        pd.testing.assert_frame_equal(f.iloc[:120],p2.iloc[:120])
        # At decision index 126, baseline ends at 119.
        self.assertEqual(p2.buy_base.iloc[126],500.)
        pd.testing.assert_frame_equal(s.candidates(f)[lambda x:x.decision_ms<=120*s.MIN].reset_index(drop=True),
            s.candidates(p2)[lambda x:x.decision_ms<=120*s.MIN].reset_index(drop=True))
    def test_missing_minute_not_flow_fail(self):
        p=sample();p.loc[100,"valid"]=False;p.loc[100,["buy_quote","sell_quote","delta_quote"]]=np.nan
        f=s.features(p);self.assertTrue((~f.complete_setup.iloc[100:107]).all())
        e=s.candidates(f);e["horizontal"]=False;e["quality_horizontal"]=False
        g=e[e.decision_ms.between(101*s.MIN,107*s.MIN)]
        self.assertFalse(s.masks(g,0)["matched"].any());self.assertFalse(s.masks(g,0)["flow_fail"].any())
    def test_absorption_sequence(self):
        p=sample();i=150
        for j,close in [(i-4,100.),(i-3,99.99),(i-2,100.01),(i-1,100.),(i,100.2)]:
            p.loc[j,["open","high","low","close"]]=[close,close+.03,close-.03,close]
        p.loc[i-3:i-1,["buy_quote","sell_quote","delta_quote"]]=[300.,1700.,-1400.]
        p.loc[i,["buy_quote","sell_quote","delta_quote"]]=[800.,200.,600.]
        e=s.candidates(s.features(p));r=e[(e.decision_ms==(i+1)*s.MIN)&(e.direction==1)&(e.rule=="A_ABSORPTION")].iloc[0]
        self.assertTrue(r.flow_pass);self.assertGreater(r.impulse_ratio,1.5);self.assertEqual(r.confirm_share,.8)
    def test_structure_frozen_anchors_and_intervals(self):
        t=200*s.MIN;start=t-7*s.MIN
        e=pd.DataFrame([dict(decision_ms=t,setup_ms=start,rule="A_ABSORPTION",direction=1,recent_lo=99.9,recent_hi=100.2,recent_start_close=100.1,close=100.3)])
        iv=pd.DataFrame([dict(level_id="expired",side=-1,start_ms=0,end_ms=start,center=100.,low=99.95,high=100.05,family="PIVOT_CLUSTER",level_first_known_ms=0),
            dict(level_id="ok",side=-1,start_ms=0,end_ms=t+100*s.MIN,center=100.,low=99.95,high=100.05,family="PIVOT_CLUSTER",level_first_known_ms=0),
            dict(level_id="later",side=-1,start_ms=start+s.MIN,end_ms=t+100*s.MIN,center=100.1,low=100.05,high=100.15,family="PIVOT_CLUSTER",level_first_known_ms=start+s.MIN)])
        an=pd.DataFrame([dict(level_id="ok",known_ms=0,anchor_ms=0),dict(level_id="ok",known_ms=70*s.MIN,anchor_ms=60*s.MIN),dict(level_id="ok",known_ms=t,anchor_ms=t-s.MIN)])
        z=s.attach_structure(e,iv,an).iloc[0]
        self.assertEqual(z.level_id,"ok");self.assertEqual(z.level_anchors,2);self.assertTrue(z.quality_horizontal)
        iv.loc[iv.level_id.eq("ok"),"end_ms"]=t-2*s.MIN
        self.assertFalse(s.attach_structure(e,iv,an).horizontal.iloc[0])
    def test_comparison_masks(self):
        g=pd.DataFrame(dict(eligible=[True,True,False,True],flow_pass=[True,False,False,True],horizontal=[True,True,True,False],quality_horizontal=[True,False,False,False],
            burst_ratio_5=[2.,2.,np.nan,1.],burst_share_5=[.8,.8,np.nan,.8]))
        m=s.masks(g,5)
        self.assertEqual(m["matched"].sum(),3);self.assertEqual(m["flow"].sum(),1)
        self.assertEqual(m["flow_quality"].sum(),1);self.assertEqual(m["flow_fail"].sum(),2)
        self.assertEqual(m["flow_no_horizontal"].sum(),0);self.assertEqual(m["horizontal_flow_fail"].sum(),1)
    def test_chart_serializes(self):
        import sys
        sys.path.append("/usr/lib/python3/dist-packages")
        from dashboard.views.quant_features_lux_micro_sequential_v13_view import case_chart
        p=sample(200);t=150*s.MIN
        grid=pd.DataFrame(dict(time_ms=np.arange(0,200*s.MIN,5000),buy_quote=1.,sell_quote=2.))
        r=pd.Series(dict(decision_ms=t,entry_ms=t+s.MIN,setup_ms=t-7*s.MIN,horizontal=True,level_low=99.,level_high=100.))
        fig=case_chart(p,p,grid,r,True)
        self.assertTrue(fig.to_json())
        self.assertEqual(len(fig.data),4)

if __name__=="__main__":unittest.main()

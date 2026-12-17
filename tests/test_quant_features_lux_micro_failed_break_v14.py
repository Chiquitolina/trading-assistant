import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_failed_break_v14 as f
from engine.live.data import quant_features_lux_micro_v1 as v

def sample(n=200):
    rng=np.random.default_rng(42);c=100+rng.normal(0,.01,n).cumsum()
    return pd.DataFrame(dict(close_ms=(np.arange(n)+1)*v.MIN,open=c,high=c+.03,low=c-.03,close=c,
        volume=10.,quote_volume=1000.,valid=True,buy_quote=500.,sell_quote=500.,delta_quote=0.))

class TestFailedBreak(unittest.TestCase):
    def test_sequence_persistence_and_recovery(self):
        p=sample();i=150
        # reference low known through i-2, one minute break, one minute recovery.
        for j in range(i-16,i-1):
            p.loc[j,["open","high","low","close"]]=[100.,100.1,99.9,100.]
        p.loc[i-1,["open","high","low","close"]]=[100.,100.01,99.7,99.8]
        p.loc[i,["open","high","low","close"]]=[99.8,100.2,99.7,100.1]
        p.loc[i-1,["buy_quote","sell_quote","delta_quote"]]=[200.,1800.,-1600.]
        p.loc[i,["buy_quote","sell_quote","delta_quote"]]=[800.,200.,600.]
        x=f.frozen_candidates(p);r=x[x.decision_ms.eq((i+1)*v.MIN)].iloc[0]
        self.assertEqual(r.range_lo,99.9);self.assertTrue(r.flow_pass);self.assertEqual(r.entry_ms,r.decision_ms+v.MIN)
        p.loc[i+1:,"close"]=300.
        y=f.frozen_candidates(p)
        pd.testing.assert_frame_equal(x[x.decision_ms<=(i+1)*v.MIN].reset_index(drop=True),y[y.decision_ms<=(i+1)*v.MIN].reset_index(drop=True))
        p.loc[i-3,"valid"]=False;p.loc[i-3,["buy_quote","sell_quote","delta_quote"]]=np.nan
        x=f.frozen_candidates(p);r=x[x.decision_ms.eq((i+1)*v.MIN)].iloc[0]
        self.assertFalse(r.eligible);self.assertFalse(r.flow_pass)
    def test_purge_exact_boundary(self):
        end=v.ms(f.DEC_END)
        e=pd.DataFrame(dict(period=["DEC_HOLDOUT"]*2,entry_ms=[end-240*v.MIN,end-239*v.MIN]))
        self.assertEqual(f.apply_purge(e).post_evaluable.tolist(),[True,False])
    def test_matched_not_evaluable_is_not_fail(self):
        e=pd.DataFrame(dict(eligible=[True,True,False],flow_pass=[True,False,False]))
        m=f.cohort_masks(e);self.assertEqual(m["matched"].sum(),2);self.assertEqual(m["flow_fail"].sum(),1)
        e.loc[2,"flow_pass"]=True
        with self.assertRaises(ValueError):f.cohort_masks(e)
    def test_price_and_grid(self):
        p=sample(2);mins=p[["close_ms","valid",*f.FIELDS]].copy();p=p.drop(columns=["valid",*f.FIELDS])
        mins.loc[1,"valid"]=False;mins.loc[1,f.FIELDS]=np.nan
        g=f.make_price_window(p,mins,0,2*v.MIN)
        grid=pd.DataFrame(dict(time_ms=np.arange(0,2*v.MIN,5000,dtype=np.int64)))
        grid["close_ms"]=(grid.time_ms//v.MIN+1)*v.MIN;grid["valid"]=grid.close_ms.eq(v.MIN)
        grid["buy_quote"]=500./12;grid["sell_quote"]=500./12;grid["delta_quote"]=0.
        grid.loc[~grid.valid,f.FIELDS]=np.nan
        f.check_grid(grid,g,0,2*v.MIN)
        grid.loc[0,"buy_quote"]+=1;grid.loc[0,"delta_quote"]+=1
        with self.assertRaisesRegex(ValueError,"mismatch"):f.check_grid(grid,g,0,2*v.MIN)
        mins.loc[1,"buy_quote"]=1.
        with self.assertRaisesRegex(ValueError,"masked"):f.make_price_window(p,mins,0,2*v.MIN)
    def test_book_constraints(self):
        start=v.ms(f.NOV_START);g=pd.DataFrame(dict(event_id=["a","b","c"],decision_ms=start+np.array([5,10,36])*v.MIN,entry_ms=start+np.array([6,11,37])*v.MIN))
        d,idx,ledger=f.sample_and_book(g,np.array([20.,-20.,10.]),np.ones(3,bool),30,"NOV_DEV",np.ones(3)*100,np.ones(3)*100)
        self.assertEqual(idx.tolist(),[0,2])
        self.assertEqual(d["executed"],2)
        self.assertAlmostEqual(d["portfolio_pct"],((1.002*1.001)-1)*100)
        self.assertTrue((ledger.entry_ms.iloc[1:].to_numpy()>=ledger.exit_ms.iloc[:-1].to_numpy()).all())
    def test_assessment_not_promote(self):
        rows=[]
        for h in f.HORIZONS:
            for p in ["NOV_DEV","NOV_CHECK","DEC_HOLDOUT"]:
                for cost in ["base","stress"]:
                    rows.append(dict(horizon=h,cohort="flow",period=p,cost=cost,enough=True,mean_bps=1. if cost=="base" or p=="DEC_HOLDOUT" else -1.,portfolio_pct=1. if cost=="base" or p=="DEC_HOLDOUT" else -1.,uplift_bps=1.))
        matrix=pd.DataFrame(rows)
        self.assertTrue(all(x["status"]=="DEC_STRESS_POSITIVE_NOV_NOT" for x in f.assess(matrix)))
        matrix.loc[matrix.period.eq("DEC_HOLDOUT"),"enough"]=False
        self.assertTrue(all(x["status"]=="INSUFFICIENT" for x in f.assess(matrix)))
    def test_chart_serialization(self):
        import sys
        sys.path.append("/usr/lib/python3/dist-packages")
        from dashboard.views.quant_features_lux_micro_failed_break_v14_view import case_chart
        p=sample(250);t=150*v.MIN
        g=pd.DataFrame(dict(time_ms=np.arange(0,250*v.MIN,5000),buy_quote=1.,sell_quote=2.))
        r=pd.Series(dict(decision_ms=t,entry_ms=t+v.MIN,range_lo=99.9))
        self.assertTrue(case_chart(p,p,g,r,45,True).to_json())

if __name__=="__main__":unittest.main()

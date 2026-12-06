import tempfile,unittest,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_v1 import Config,Features,empirical,select_pairs,wilder_atr
from engine.live.data.quant_features_audit_v1 import Post,run,DAY,split_bounds,references,Stats
from engine.live.data.rsi_market_history_v351 import save_symbol,make_plan
from engine.live.data.rsi_pump_divergence_v2 import STEP,wilder,aggregate


def bars(n=1000,seed=12):
    rng=np.random.default_rng(seed);c=100*np.exp(np.cumsum(rng.normal(0,.003,n)));o=np.r_[c[0],c[:-1]];h=np.maximum(o,c)*1.001;l=np.minimum(o,c)*.999;q=100+rng.random(n)*10
    return np.column_stack([o,h,l,c,q,q*c,wilder(c)])

def setup(b,tf=1,cal=600):
    t=(np.arange(len(b))+1)*tf*STEP
    return Features(b,t,tf,0,cal*tf*STEP,Config(min_cal=100)),t

class FeatureTests(unittest.TestCase):
    def test_empirical_ties_and_constant(self):
        p,z,n=empirical(np.array([1.,2.,3.,np.nan]),np.ones(100),100);self.assertEqual(n,100);np.testing.assert_equal(p,[0,100,100,np.nan]);self.assertTrue(np.isnan(z).all())
    def test_insufficient_calibration(self):
        p,z,n=empirical([1.],[1.,2.],100);self.assertEqual(n,2);self.assertTrue(np.isnan(p[0]));self.assertTrue(np.isnan(z[0]))
    def test_atr_causal_gap(self):
        b=bars(80);ok=np.ones(80,bool);ok[30]=False;a=wilder_atr(b,ok,14);self.assertTrue(np.isnan(a[30:45]).all());self.assertTrue(np.isfinite(a[45]))
    def test_base_before_anchor(self):
        b=bars();f,t=setup(b);a=f.impulse('SHORT',3);i=800;j=a['base_i'][i];self.assertLess(j,i-3);self.assertGreaterEqual(j,i-3-60);self.assertAlmostEqual(a['base_price'][i],min(b[i-63:i-3,2]));self.assertAlmostEqual(a['base_atr'][i],f.atr[j-1]);self.assertAlmostEqual(a['move_pct'][i],100*(b[i,1]/b[j,2]-1))
    def test_long_actual_price(self):
        b=bars();f,t=setup(b);a=f.impulse('LONG',3);i=800;j=a['base_i'][i];self.assertAlmostEqual(a['base_price'][i],max(b[i-63:i-3,1]));self.assertAlmostEqual(a['move_pct'][i],100*(1-b[i,2]/b[j,1]))
    def test_scale_invariance(self):
        b=bars();f,_=setup(b);b[:,:4]*=10;g,_=setup(b);a=f.impulse('SHORT',3);z=g.impulse('SHORT',3)
        for k in ('move_pct','impulse_atr','impulse_percentile','impulse_robust_z','impulse_rv'):np.testing.assert_allclose(a[k],z[k],equal_nan=True,atol=1e-9)
    def test_future_independence(self):
        b=bars();f,_=setup(b);b[901:,:4]*=2;g,_=setup(b)
        for direction in ('SHORT','LONG'):
            a=f.impulse(direction,3);z=g.impulse(direction,3)
            for k in ('move_pct','impulse_atr','impulse_percentile','impulse_robust_z','impulse_rv'):np.testing.assert_allclose(a[k][:901],z[k][:901],equal_nan=True)
    def test_gap_excludes(self):
        b=bars();b[790]=np.nan;f,_=setup(b);a=f.impulse('SHORT',3);self.assertTrue(np.isnan(a['move_pct'][800]))
    def test_pair_no_percent_gate(self):
        b=bars();i=800;j=797;price=100.;b[730:805,:4]=price;b[730:805,1]=100.01;b[730:805,2]=99.99;b[730:805,6]=50
        b[j,1]=100.02;b[i,1]=100.03;b[j-1:i+1,6]=[80,96,70,75,85];b[i+1:i+3,1]=100.01;b[i+1:i+3,6]=80
        f,t=setup(b);e=f.pairs('SHORT',t[600],t[900]);x=e[(e.anchor_ms==t[j])&(e.h2_ms==t[i])];self.assertIn('FORMATION',set(x.stage));self.assertIn('CONFIRM_2',set(x.stage));self.assertLess(x.iloc[0].move_pct,.1)
    def test_first_pair_before_future(self):
        e=pd.DataFrame([dict(stage='FORMATION',pair_id='a',anchor_ms=1,close_ms=2,move_pct=10),dict(stage='FORMATION',pair_id='b',anchor_ms=1,close_ms=3,move_pct=11),dict(stage='CONFIRM_1',pair_id='b',anchor_ms=1,close_ms=4,move_pct=11)])
        self.assertEqual(select_pairs(e,'M0',5,'BASE').pair_id.tolist(),['a'])
    def test_post_direction_and_delay(self):
        b=np.tile([100.,100.,100.,100.,1.,1.,50.],(100,1));b[11:16,:4]=[100,103,99,102];e=pd.DataFrame([dict(direction='LONG',close_ms=10*STEP,base_atr=1),dict(direction='SHORT',close_ms=10*STEP,base_atr=1)]);x=Post(b,0,100*STEP,1).attach(e);self.assertEqual(x.entry_ms.tolist(),[11*STEP]*2);np.testing.assert_allclose(x.mfe_5,[3,1]);np.testing.assert_allclose(x.mae_5,[1,3]);np.testing.assert_allclose(x.return_5,[2,-2]);np.testing.assert_allclose(x.mfe_atr_5,[3,1]);self.assertTrue(Post(b,0,15*STEP,1).attach(e).mfe_5.isna().all())
    def test_split(self):
        self.assertEqual(split_bounds(dict(start_ms=0,end_ms=30*DAY)),(10*DAY,20*DAY))
    def test_spill_exact(self):
        e=pd.DataFrame([dict(direction='LONG',close_ms=10*STEP,base_atr=1)])
        x=Post(bars(100),0,100*STEP,1).attach(e);a=Stats();a.add(x,5,'BTC',100*STEP)
        with tempfile.TemporaryDirectory() as tmp:
            a.spill(Path(tmp)/'a');self.assertEqual(a.bytes(),0);a.add(x,5,'BTC',100*STEP)
            z=Stats();z.add(x,5,'BTC',100*STEP);z.add(x,5,'BTC',100*STEP);self.assertEqual(a.result(),z.result())
    def test_chart_blind(self):
        from dashboard.views.quant_features_v1_chart import chart
        b=bars(100);t=(np.arange(100)+1)*STEP;r=pd.Series(dict(direction='SHORT',close_ms=t[60],base_ms=t[40],anchor_ms=t[55],h2_ms=t[60]));fig=chart(b,t,r,False,30,20)
        self.assertEqual(len(fig.data[0].x),30);self.assertEqual(pd.Timestamp(fig.data[0].x[-1]).value//10**6,t[60]);self.assertEqual(pd.Timestamp(fig.layout.shapes[-1].x0).value//10**6,t[60]);self.assertGreater(len(chart(b,t,r,True,30,20).data[0].x),30)
    def test_full_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)/'data';d.mkdir();p=make_plan('2026-01-01','2026-01-07',['BTCUSDT']);(d/'plan.json').write_text(json.dumps(p));b=bars(7*1440);# guarantee stored RSI valid after warmup
            save_symbol(d,p,'BTCUSDT',b,[],[]);o=Path(tmp)/'out';r=run(d,o,tfs=(5,),cfg=Config(min_cal=100));self.assertEqual(r['phase'],'COMPLETE');self.assertTrue((o/'matrix.csv').is_file());self.assertFalse((o/'RUNNING').exists());self.assertEqual(r['symbols'],['BTCUSDT']);self.assertGreater(r['impulse_crossings'],0)
            with self.assertRaises(FileExistsError):run(d,o,tfs=(5,),cfg=Config(min_cal=100))
if __name__=='__main__':unittest.main()

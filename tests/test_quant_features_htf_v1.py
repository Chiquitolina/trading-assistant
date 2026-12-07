import tempfile, unittest, json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_htf_v1 import Config,Features,HORIZONS
from engine.live.data.quant_features_htf_audit_v1 import Post,Matrix,run,DAY,STEP
from engine.live.data.quant_features_v1 import Features as OldFeatures
from engine.live.data.rsi_pump_divergence_v2 import aggregate,wilder
from engine.live.data.rsi_market_history_v351 import make_plan,save_symbol


def bars(n,seed=12):
    rng=np.random.default_rng(seed);c=100*np.exp(np.cumsum(rng.normal(0,.003,n)));o=np.r_[c[0],c[:-1]];h=np.maximum(o,c)*1.001;l=np.minimum(o,c)*.999;q=100+rng.random(n)*10
    return np.column_stack([o,h,l,c,q,q*c,wilder(c)])

class HTFTests(unittest.TestCase):
    def test_aggregation(self):
        b=bars(181); a,t=aggregate(b,0,60);self.assertEqual(len(a),3);self.assertEqual(t.tolist(),[60*STEP,120*STEP,180*STEP]);self.assertEqual(a[0,1],b[:60,1].max());self.assertEqual(a[0,3],b[59,3]);b[62]=np.nan;a,t=aggregate(b,0,60);self.assertTrue(np.isnan(a[1]).all())
    def test_window_and_calibration(self):
        b=bars(744);t=(np.arange(len(b))+1)*60*STEP;f=Features(b,t,60,24*60*STEP,264*60*STEP);self.assertEqual(f.window,24);self.assertEqual(int(f.cal.sum()),240);a=f.impulse('SHORT',3);self.assertLessEqual(a['cal_n'],240);i=500;self.assertEqual(a['base_price'][i],b[i-3-24:i-3,2].min());self.assertLess(a['base_i'][i],i-3)
        with self.assertRaises(ValueError):OldFeatures(b,t,60,0,t[239])
        with self.assertRaises(ValueError):Features(b,t,60,0,t[239],Config(window_min=60))
    def test_future_independence(self):
        b=bars(744);t=(np.arange(len(b))+1)*60*STEP;f=Features(b,t,60,0,t[239]);b[601:,:4]*=2;g=Features(b,t,60,0,t[239]);
        for side in ('SHORT','LONG'):
            a=f.impulse(side,3);z=g.impulse(side,3)
            for k in ('move_pct','impulse_atr','impulse_percentile','impulse_robust_z','impulse_rv'):np.testing.assert_allclose(a[k][:601],z[k][:601],equal_nan=True)
    def test_post_and_split(self):
        b=np.tile([100.,100.,100.,100.,1.,1.,50.],(2000,1));b[61:121,:4]=[100,103,99,102];e=pd.DataFrame([dict(direction='LONG',tf=60,stage='FORMATION',close_ms=60*STEP,base_atr=1.)]);x=Post(b,0,2000*STEP).attach(e);self.assertEqual(x.entry_ms.iloc[0],61*STEP);self.assertAlmostEqual(x.mfe_60.iloc[0],3);self.assertAlmostEqual(x.return_60.iloc[0],2);self.assertTrue(all('mfe_'+str(h) in x for h in HORIZONS));m=Matrix(0,120*STEP,2000*STEP);m.add(x,'BTC','DIVERGENCE','M0',2.,'BASE');self.assertEqual(m.frame().dev_evaluable.sum(),0);b[70]=np.nan;self.assertTrue(Post(b,0,2000*STEP).attach(e).mfe_60.isna().all())
    def test_pair_both_sides(self):
        b=bars(744);t=(np.arange(len(b))+1)*60*STEP;j=497;i=500;b[440:505,:4]=100;b[440:505,1]=100.01;b[440:505,2]=99.99;b[440:505,6]=50;b[j,1]=100.02;b[i,1]=100.03;b[j-1:i+1,6]=[80,96,70,75,85];b[i+1:i+3,6]=80;f=Features(b,t,60,0,t[239]);e=f.pairs('SHORT',t[239],t[700]);self.assertIn('CONFIRM_2',set(e[(e.anchor_ms==t[j])&(e.h2_ms==t[i])].stage));b[:,:4]=200-b[:,[0,2,1,3]];b[:,6]=100-b[:,6];f=Features(b,t,60,0,t[239]);e=f.pairs('LONG',t[239],t[700]);self.assertIn('CONFIRM_2',set(e[(e.anchor_ms==t[j])&(e.h2_ms==t[i])].stage))
    def test_full_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)/'data';d.mkdir();p=make_plan('2026-01-01','2026-01-31',['BTCUSDT']);(d/'plan.json').write_text(json.dumps(p));save_symbol(d,p,'BTCUSDT',bars(31*1440),[],[]);o=Path(tmp)/'out';plan=run(d,o,plan_only=True);self.assertFalse(o.exists());self.assertEqual(plan['tfs'],[60]);r=run(d,o);self.assertEqual(r['phase'],'COMPLETE');self.assertGreater(r['impulse_crossings'],0);self.assertFalse((o/'RUNNING').exists());self.assertEqual(set(pd.read_csv(o/'matrix.csv').horizon_min),set(HORIZONS));self.assertEqual(set(pd.read_csv(o/'matrix.csv').tf),{60});self.assertTrue((o/'references'/'BTCUSDT.csv.gz').exists());
            with self.assertRaises(FileExistsError):run(d,o)
if __name__=='__main__':unittest.main()

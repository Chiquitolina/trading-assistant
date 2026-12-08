import tempfile,unittest
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_orderflow_v15 as m
from engine.live.data import quant_features_orderflow_v14 as old
from engine.live.data.quant_features_orderflow_v15_reconstruct import reconstruct_diagnostic
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from dashboard.views.quant_features_orderflow_v15_chart import chart
from test_quant_features_orderflow_v14 import fixture,event,D,DAY

class V15(unittest.TestCase):
    def test_reconstruction_same_as_parent(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120);g[50,5]*=2
            fs,diag=reconstruct_diagnostic(g,D,[1,3,5,15,60],d,'TEST',a,D,D+DAY)
            ref=old.reconstruct(g,D,[1,3,5,15,60],d,'TEST',a,D,D+DAY)
            for tf in fs:pd.testing.assert_frame_equal(fs[tf],ref[tf])
            self.assertEqual(len(diag),1);self.assertIn('QUOTE_MISMATCH',diag.reason.iloc[0]);self.assertEqual(diag.close_ms.iloc[0],D+51*60000)
    def test_missing_and_discontinuous(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,60);fs,diag=reconstruct_diagnostic(g,D,[1],d,'TEST',{},D,D+DAY);self.assertEqual(len(diag),60);self.assertTrue(diag.reason.eq('MISSING_ARCHIVE').all());self.assertFalse(fs[1].valid.any())
            fs,_=reconstruct_diagnostic(g,D,[1],d,'TEST',a,D,D+DAY);x=fs[1].drop(index=3).reset_index(drop=True);y=m.align(fs[1].close_ms.to_numpy(),x,1)
            self.assertFalse(y.valid.iloc[3]);self.assertEqual(y.segment.iloc[4],2);self.assertEqual(y.open.iloc[4],0)
    def test_all_panels_and_blind(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120);fs,_=reconstruct_diagnostic(g,D,[1],d,'TEST',a,D,D+DAY);b,t=aggregate(g,D,1);r=event(g)
            fig,_,x,e,p=chart(b,t,r,fs[1],False,80,30);self.assertEqual(len(x),25);self.assertTrue(p.empty);self.assertTrue(e.known_ms.le(r.close_ms).all());fig.to_json()
            f,_,y,z,p=chart(b,t,r,fs[1],True,80,30);self.assertEqual(len(y),55);self.assertEqual(len(p),30);pd.testing.assert_frame_equal(x,y.iloc[:len(x)].reset_index(drop=True));pd.testing.assert_frame_equal(e,z[z.known_ms.le(r.close_ms)].reset_index(drop=True));self.assertEqual([len(q.x) for q in f.data if q.type=='candlestick'],[55,55]);f.to_json()
    def test_independent_and_triple_both_directions(self):
        for sign in [1,-1]:
            pr=np.array([0,1,4,2,1,2,3,5,3,1,0.]);cv=np.array([0,1,4,3,2,1,1,2,1,0,-1.]);rs=np.array([50,55,90,65,50,55,60,80,60,50,40.]);b=np.zeros((len(pr),7));b[:,0]=b[:,3]=100+sign*pr;b[:,1]=b[:,3]+.1;b[:,2]=b[:,3]-.1;b[:,6]=rs if sign==1 else 100-rs;t=D+np.arange(1,len(pr)+1)*60000;x=pd.DataFrame(dict(close_ms=t,segment=1.,close=sign*cv,delta_quote=np.diff(np.r_[0,sign*cv]),buy_quote=100.,sell_quote=100.))
            e=m.scan(b,t,x);v=e[e.detector.eq('TRIPLE_DIVERGENCE')];self.assertEqual(len(v),1);self.assertEqual(v.side.iloc[0],'SHORT' if sign==1 else 'LONG');self.assertEqual(v.known_ms.iloc[0],t[9]);self.assertEqual(v.pivot_ms.iloc[0],t[7]);self.assertTrue((e.detector=='PRICE_CVD_DIVERGENCE').any())
            x.loc[5,'segment']=np.nan;x.loc[6:,'segment']=2.;e=m.scan(b,t,x);self.assertFalse((e.detector=='TRIPLE_DIVERGENCE').any())
    def test_prefix_invariance(self):
        n=100;rng=np.random.default_rng(13);pr=100+np.cumsum(rng.normal(0,.5,n));cv=np.cumsum(rng.normal(0,10,n));b=np.column_stack([pr,pr+.1,pr-.1,pr,np.ones(n),np.ones(n),rng.uniform(10,90,n)]);t=D+np.arange(1,n+1)*60000;x=pd.DataFrame(dict(close_ms=t,segment=1.,close=cv,delta_quote=np.diff(np.r_[0,cv]),buy_quote=100.,sell_quote=100.));a=m.scan(b,t,x)
        for k in [20,40,70]:
            z=m.scan(b[:k],t[:k],x.iloc[:k]);pd.testing.assert_frame_equal(z,a[a.known_ms.le(t[k-1])].reset_index(drop=True),check_dtype=False)
    def test_days_and_windows(self):
        self.assertEqual(m.requested_days(D+DAY,D+DAY+60000,1),['2026-11-22','2026-11-23'])
    def test_zero_volume_not_fabricated(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,60);g[0,4:6]=0;fs,diag=reconstruct_diagnostic(g,D,[1,60],d,'TEST',a,D,D+DAY);self.assertFalse(fs[1].valid.iloc[0]);self.assertFalse(fs[60].valid.iloc[0]);self.assertIn('ZERO_REFERENCE_VOLUME',diag.reason.iloc[0])
if __name__=='__main__':unittest.main()

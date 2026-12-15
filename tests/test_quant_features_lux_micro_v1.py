import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m

def fixture(n=1600):
    rng=np.random.default_rng(22);c=100*np.exp(np.cumsum(rng.normal(0,.001,n)));o=np.r_[c[0],c[:-1]];return pd.DataFrame(dict(close_ms=(np.arange(n)+1)*v.MIN,open=o,high=np.maximum(c,o)*1.001,low=np.minimum(c,o)*.999,close=c,volume=100.,quote_volume=10000.))
class Tests(unittest.TestCase):
    def test_aggregate_alignment_and_gap(self):
        x=fixture(15);a=v.aggregate(x,5);self.assertEqual(len(a),3);self.assertEqual(a.close_ms.tolist(),[5*v.MIN,10*v.MIN,15*v.MIN]);self.assertEqual(a.volume.iloc[0],500);self.assertEqual(a.open.iloc[0],x.open.iloc[0]);self.assertEqual(a.close.iloc[0],x.close.iloc[4]);self.assertEqual(len(v.aggregate(x.drop(index=2),5)),2);self.assertEqual(len(v.aggregate(x,3)),5);self.assertEqual(len(v.aggregate(x,15)),1)
    def test_duplicate_and_order(self):
        x=fixture(15)
        with self.assertRaises(ValueError):v.validate(pd.concat([x,x]))
        with self.assertRaises(ValueError):v.validate(x.iloc[::-1])
        with self.assertRaises(ValueError):v.merge([x,x.assign(close=x.close*1.00001)])
        self.assertEqual(len(v.merge([x,x])),15)
    def test_bad_price_volume(self):
        x=fixture(5)
        with self.assertRaises(ValueError):v.validate(x.assign(volume=-1))
        with self.assertRaises(ValueError):v.validate(x.assign(low=0))
    def test_missing(self):
        self.assertEqual(v.gaps(fixture(10).drop(index=[1,2,6]),0,10*v.MIN),[(v.MIN,3*v.MIN),(6*v.MIN,7*v.MIN)])
    def test_pivot_confirmation(self):
        t=np.arange(12)*5*v.MIN;h=np.array([1,2,5,2,1,2,5,2,1,2,3,2.]);l=h*.8;mem=v.Memory(5)
        for i in range(8):mem.update(i,t,h,l)
        self.assertFalse(any(a['family']=='PIVOT_CLUSTER' and a['side']==1 for a in mem.active()));mem.update(8,t,h,l);q=[a for a in mem.active() if a['family']=='PIVOT_CLUSTER' and a['side']==1];self.assertEqual(len(q),1);self.assertEqual(q[0]['level_first_known_ms'],t[8]);self.assertEqual(q[0]['first_anchor_ms'],t[2])
    def test_wilder(self):
        np.testing.assert_array_equal(v.wilder(np.arange(20.),6)[6:],100);np.testing.assert_array_equal(v.wilder(np.ones(20),6)[6:],50)
    def test_future_prefix(self):
        a=v.aggregate(fixture(2200),5);cut=int(a.close_ms.iloc[350]);_,c,e=v.scan(a,5,1440*v.MIN,int(a.close_ms.iloc[-1]));_,cc,ee=v.scan(a.iloc[:351],5,1440*v.MIN,cut);pd.testing.assert_frame_equal(c[c.contact_ms<=cut].reset_index(drop=True),cc);pd.testing.assert_frame_equal(e[e.signal_ms<=cut].reset_index(drop=True),ee);self.assertTrue((e.level_first_known_ms<e.decision_ms).all());self.assertTrue((e.decision_ms<e.entry_ms).all())
    def test_execution(self):
        p=np.array([[[100,102,98,100]],[[100,102,98,100]]]);e,x,n,r,a,*_=m.outcomes(p,np.array([1,-1]),1,1,1);self.assertEqual(r.tolist(),['SL','SL']);self.assertTrue(a.all());np.testing.assert_allclose(x,[99,101]);self.assertEqual(n.tolist(),[1,1])
    def test_gap_open(self):
        p=np.array([[[100,100,100,100],[97,102,96,101]],[[100,100,100,100],[102,103,97,98]]]);_,x,_,r,a,*_=m.outcomes(p,np.array([1,1]),1,1,2);np.testing.assert_allclose(x,[97,101]);self.assertEqual(r.tolist(),['SL','TP']);self.assertFalse(a.any())
    def test_time_exit_and_slots(self):
        p=np.array([[[100,102,98,101],[101,102,100,102]]]);_,x,n,r,*_=m.outcomes(p,[1],0,0,2);self.assertEqual((x[0],n[0],r[0]),(102,2,'TE'));np.testing.assert_array_equal(m.choose([1,2,4,5],[4,3,5,6]),[0,2,3]);self.assertLess(m.net_pct(np.array([100.]),np.array([100.]),[1],4,11)[0],m.net_pct(np.array([100.]),np.array([100.]),[1],4,1)[0])
    def test_real_parity(self):
        # Reference scalar path for arbitrary barriers; check against vectorized implementation.
        rng=np.random.default_rng(1);p=[]
        for _ in range(50):
            c=100+np.cumsum(rng.normal(0,.3,20));o=np.r_[100,c[:-1]];p.append(np.column_stack([o,np.maximum(o,c)+.15,np.minimum(o,c)-.15,c]))
        p=np.asarray(p);d=np.where(np.arange(len(p))%2,1,-1);_,x,n,r,a,*_=m.outcomes(p,d,.5,.75,20)
        for i,path in enumerate(p):
            en=path[0,0];tp=en*(1+d[i]*.005);sl=en*(1-d[i]*.0075);expected=(path[-1,3],20,'TE',False)
            for j,(op,hi,lo,cl) in enumerate(path,1):
                if (op-sl)*d[i]<=0:expected=(op,j,'SL',False);break
                if (op-tp)*d[i]>=0:expected=(tp,j,'TP',False);break
                s=((lo if d[i]==1 else hi)-sl)*d[i]<=0;t=((hi if d[i]==1 else lo)-tp)*d[i]>=0
                if s:expected=(sl,j,'SL',t);break
                if t:expected=(tp,j,'TP',False);break
            self.assertAlmostEqual(x[i],expected[0]);self.assertEqual((n[i],r[i],a[i]),expected[1:])
if __name__=='__main__':unittest.main()

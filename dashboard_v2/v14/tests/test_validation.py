import unittest
import numpy as np
import pandas as pd
from v14.validate import block_ci,holm,matched,ms,stage,CONDITIONS
from v13 import engine as e
class ValidationTests(unittest.TestCase):
    def test_full_family(self):
        self.assertEqual(len(CONDITIONS)*2*2,64)
        p=holm([.0001,.03,np.nan,1]);self.assertAlmostEqual(p[0],.0004);self.assertTrue(np.isnan(p[2]))
    def test_block_sign(self):
        a=np.tile([2.,1.],(28,1));lo,hi,p=block_ci(a)
        self.assertEqual((lo,hi),(2,2));self.assertAlmostEqual(p,2/20001)
    def test_matching(self):
        z=pd.DataFrame([dict(day='2026-12-01',vb=0,rb=0,treated=True,n=2,range_pct=4),dict(day='2026-12-01',vb=0,rb=0,treated=False,n=4,range_pct=4),dict(day='2026-12-02',vb=0,rb=0,treated=True,n=2,range_pct=6)])
        r,_=matched(z,['day','vb','rb'],'range_pct',['2026-12-01','2026-12-02'])
        self.assertEqual(r['delta'],1);self.assertEqual(r['coverage'],.5)
    def test_feature_prefix_invariance(self):
        rng=np.random.default_rng(5);n=500;c=100*np.exp(np.cumsum(rng.normal(0,.001,n)))
        d=pd.DataFrame({'close':c,'quote':rng.uniform(1,2,n),'taker_quote':rng.uniform(.2,.5,n)})
        pd.testing.assert_frame_equal(e.features(d.iloc[:350]),e.features(d).iloc[:350])
    def test_causal_rank_independent_of_labels(self):
        s=pd.DataFrame({'symbol':['A','B'],'available_at':[900000,900000],'quote60':[1,2],'ret60':[1,-1]})
        z=e.context(s);self.assertEqual(z.loc[z.symbol.eq('B'),'rank'].item(),1);self.assertEqual(z.panel_n.tolist(),[2,2])
    def test_label_purge(self):
        old=e.START,e.SPLIT,e.END
        try:
            t=ms('2026-11-30');n=1700;rng=np.random.default_rng(9);c=100*np.exp(np.cumsum(rng.normal(0,.001,n)))
            d=pd.DataFrame({'time':t+np.arange(n)*60000,'close':c,'high':c*1.001,'low':c*.999,'quote':rng.uniform(1,2,n),'taker_quote':rng.uniform(.2,.5,n),'trades':1})
            e.START,e.SPLIT,e.END=t,t,ms('2026-12-01')
            a=e.build_symbol(d,'A','COIN')
            self.assertTrue(len(a)>0);self.assertTrue((a.label_available_at<=ms('2026-12-01')).all())
            e.START,e.SPLIT,e.END=ms('2026-12-01')-1,ms('2026-12-01'),ms('2026-12-02')
            b=e.build_symbol(d,'A','COIN')
            self.assertEqual(b.available_at.min(),ms('2026-12-01'));self.assertTrue((b.label_available_at>b.available_at).all())
        finally:e.START,e.SPLIT,e.END=old
if __name__=='__main__':unittest.main()

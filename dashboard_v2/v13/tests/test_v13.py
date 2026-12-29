import unittest
from pathlib import Path
import numpy as np,pandas as pd
from v13.engine import *
from v13.research import holm
class Test(unittest.TestCase):
 def data(self,n=500):
    t=START+np.arange(n)*60000
    c=100+np.sin(np.arange(n)/50)
    return pd.DataFrame(dict(time=t,open=c,high=c+.1,low=c-.1,close=c,quote=1000.,taker_quote=510.,trades=3))
 def test_prefix(self):
    d=self.data();pd.testing.assert_frame_equal(features(d).iloc[:350],features(d.iloc[:350]))
 def test_label_time(self):
    d=self.data();a=build_symbol(d,'BTCUSDT','COIN');self.assertTrue(len(a)>0);self.assertTrue((a.label_available_at-a.available_at==a.horizon*60000).all())
 def test_gap(self):
    d=self.data(600).drop(index=300);a=build_symbol(d,'BTCUSDT','COIN')
    self.assertTrue(a.empty) # both contiguous segments < 316
 def test_context_no_future(self):
    d=self.data();s=causal_snapshots(d,'BTCUSDT','COIN');a=causal_snapshots(d.iloc[:350],'BTCUSDT','COIN')
    pd.testing.assert_frame_equal(s[s.available_at<=START+350*60000].reset_index(drop=True),a)
 def test_split(self):
    d=self.data(700);d['time']=d.time-START+SPLIT-400*60000
    a=build_symbol(d,'BTCUSDT','COIN');self.assertTrue((a.loc[a.split=='explore'].label_available_at<=SPLIT).all())
 def test_context_rank(self):
    t=START+900000;s=pd.DataFrame({'symbol':['BTCUSDT','AUSDT','BUSDT'],'available_at':[t]*3,'quote60':[10.,20.,30.],'ret60':[1.,-1.,2.]})
    z=context(s);self.assertEqual(z.loc[z.symbol=='BUSDT','rank'].iloc[0],1);self.assertAlmostEqual(z.breadth.iloc[0],2/3)
 def test_holm(self):np.testing.assert_allclose(holm([.01,.04,.03]),[.03,.06,.06])
if __name__=='__main__':unittest.main()

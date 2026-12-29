import unittest,numpy as np,pandas as pd
from analyze import features,labels,segment
from download import audit
from resample import reconstruct
class Test(unittest.TestCase):
 def data(self,n=300):
  t=1793491200000+np.arange(n)*60000
  c=100+np.arange(n)*.001
  return pd.DataFrame(dict(time=t,close_time=t+59999,open=c,high=c+.2,low=c-.2,close=c,quote=100.,volume=1.,trades=2,taker_base=.5,taker_quote=50.))
 def test_prefix(self):
  d=self.data(400);a=features(d);b=features(d.iloc[:300]);pd.testing.assert_frame_equal(a.iloc[:300],b)
 def test_ambiguous(self):
  d=self.data(4);h,y,u,v=next(labels(d));self.assertEqual(h,1);self.assertEqual(u[0,0],1);self.assertEqual(v[0,0],1)
 def test_future_only(self):
  d=self.data(4);d.loc[0,'high']=500;d.loc[0,'low']=1;_,y,_,_=next(labels(d));self.assertAlmostEqual(y.up.iloc[0],.201);self.assertAlmostEqual(y.down.iloc[0],-.199)
 def test_resample(self):
  d=self.data(16);a=reconstruct(d,5);self.assertEqual(len(a),3);self.assertEqual(a.available_at.iloc[0],d.time.iloc[0]+300000);pd.testing.assert_frame_equal(a.iloc[:2].reset_index(drop=True),reconstruct(d.iloc[:12],5).reset_index(drop=True))
 def test_gap(self):
  d=self.data(4);d.loc[2:,'time']+=60000;self.assertEqual(len(set(segment(d))),2)
 def test_audit(self):
  d=self.data(4);self.assertEqual(audit(d,'2026-11')['rows'],4);d.loc[1,'high']=1
  with self.assertRaises(AssertionError):audit(d,'2026-11')
 def test_horizon(self):
  d=self.data(250)
  for h,y,_,_ in labels(d):self.assertEqual(len(y),250-h)
 def test_barrier_order(self):
  d=self.data(5);d.loc[1,'high']=100.6;d.loc[1,'low']=99.9;d.loc[2,'low']=99.3
  h,y,a,b=list(labels(d))[1];self.assertEqual(h,3);self.assertEqual(a[3,0],1);self.assertEqual(b[3,0],2)
if __name__=='__main__':unittest.main()

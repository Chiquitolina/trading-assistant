import unittest
import numpy as np
import pandas as pd
from .event_research import discover,evaluate
class Test(unittest.TestCase):
 def test_causal_and_gap(self):
  n=800;t=np.arange(n,dtype='int64')*100000000+1700000000000000000
  d=pd.DataFrame(dict(available_ns=t,segment=1,bid=100.,ask=100.01))
  for k in (5,10,20,50):d[f'obi_{k}']=.8
  e=discover(d);self.assertTrue(len(e)>0);self.assertTrue((e.signal_ns>=t[0]+5e9).all());r=evaluate(d,e,horizons=(1,),latencies=(500,));self.assertTrue(len(r)>0);self.assertTrue((r.entry_ns>=r.signal_ns+500000000).all());self.assertTrue((r.net_bps<0).all());d.loc[55:,'segment']=2;self.assertTrue(evaluate(d,e,horizons=(1,),latencies=(500,)).empty)
if __name__=='__main__':unittest.main()

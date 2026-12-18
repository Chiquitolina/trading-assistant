import unittest
import pandas as pd
from .interaction_memory import detect

S=10**9
def tape(items):
    return pd.DataFrame(items,columns=['ns','price','delta'])

class Tests(unittest.TestCase):
    def test_depletion_recovery(self):
        frames=[(0,10001,{10000:20}),(S,10001,{10000:20}),
                (2*S,10001,{10000:2}),(3*S,10001,{10000:12})]
        t=tape([(2*S,10000,-8),(3*S,10000,-4)])
        e=detect(frames,t,[],bin_usd=1,min_age=1,approach_bps=3)
        self.assertEqual(e.episode.nunique(),1)
        self.assertIn('ABSORPTION_PROXY',e.stage.values)
        self.assertEqual(e[e.stage=='ABSORPTION_PROXY'].iloc[0].signal_ns,3*S)
    def test_no_break_without_approach(self):
        e=detect([(0,10020,{10000:20}),(S,9990,{})],tape([]),[],bin_usd=1,min_age=0)
        self.assertNotIn('BREAK_PROXY',e.stage.values)
    def test_gap_resets(self):
        f=[(0,10001,{10000:20}),(S,10001,{10000:20}),(2*S,9990,{})]
        e=detect(f,tape([]),[2*S],bin_usd=1,min_age=1)
        self.assertNotIn('BREAK_PROXY',e.stage.values)
    def test_retest_and_prefix(self):
        f=[(0,10001,{10000:20}),(S,10001,{10000:20}),
           (2*S,10001,{10000:22}),(3*S,10008,{10000:22}),
           (4*S,10001,{10000:22})]
        t=tape([(2*S,10000,-2),(4*S,10000,-1)])
        e=detect(f,t,[],bin_usd=1,min_age=1)
        self.assertIn('RETEST',e.stage.values)
        prefix=detect(f[:3],t[t.ns<=2*S],[],bin_usd=1,min_age=1)
        pd.testing.assert_frame_equal(e[e.signal_ns<=2*S].reset_index(drop=True),prefix)
    def test_expiry(self):
        f=[(i*S,10001,{10000:20 if i==0 else 2}) for i in range(5)]
        e=detect(f,tape([]),[],bin_usd=1,min_age=1,memory_seconds=2)
        self.assertIn('EXPIRED',e.stage.values)

if __name__=='__main__': unittest.main()

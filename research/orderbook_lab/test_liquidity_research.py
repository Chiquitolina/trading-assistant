import unittest
from .liquidity_research import replay
class TestReplay(unittest.TestCase):
 def test_fixed_price_and_gap(self):
    rows=[dict(kind='snapshot',session='a',recv_ns=100,data=dict(bids=[['100','2']],asks=[['101','3']],lastUpdateId=1)),dict(kind='depth',session='a',recv_ns=90,data=dict(U=1,u=2,pu=0,b=[],a=[])),dict(kind='depth',session='a',recv_ns=110,data=dict(U=3,u=3,pu=2,b=[],a=[['101','5']])),dict(kind='gap',session='a',recv_ns=120)]
    # narrow spread for the 10 bps band
    rows[0]['data']['asks']=[['100.1','3']];rows[2]['data']['a']=[['100.1','5']]
    self.assertEqual(list(replay(rows)),[(110,1,'ask',100.1,2.)])

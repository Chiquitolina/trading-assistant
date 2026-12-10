import io
import unittest
import pandas as pd
from dashboard.views.quant_features_long_catalog_v166 import read_candidates,KEY,RSI

class SparseCatalog(unittest.TestCase):
    def setUp(self):
        self.row=dict(symbol='X',pair_id='p',entry_ms=2,close_ms=1,tf=3,direction='LONG',
                      flow_status='OK',p_exhaustion_24=1,**{'cohort_M1>=10':True})
        self.events=pd.DataFrame([dict(**self.row,stage='FORMATION',rsi_h1=12,rsi_h2=18,delta_rsi=6)])
    def test_empty(self):
        buf=io.StringIO(','.join(self.row)+'\n')
        self.assertTrue(read_candidates(buf,lambda:self.fail()).empty)
    def test_nonmatching(self):
        raw=pd.DataFrame([dict(self.row,direction='SHORT')])
        self.assertTrue(read_candidates(io.StringIO(raw.to_csv(index=False)),lambda:self.fail()).empty)
    def test_recover(self):
        buf=io.StringIO(pd.DataFrame([self.row]).to_csv(index=False))
        self.assertEqual(read_candidates(buf,lambda:self.events).iloc[0].delta_rsi,6)
    def test_unmatched(self):
        buf=io.StringIO(pd.DataFrame([self.row]).to_csv(index=False))
        with self.assertRaises(ValueError):
            read_candidates(buf,lambda:self.events.assign(pair_id='other'))

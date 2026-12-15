import unittest
import pandas as pd
import numpy as np
from engine.live.data.quant_features_lux_micro_exhaustion_v12 import attach,masks
from engine.live.data import quant_features_lux_micro_v1 as v
class TestV12(unittest.TestCase):
    def test_prefix_and_timestamp(self):
        n=1000;t=(np.arange(n)+1)*v.MIN;c=100+np.sin(np.arange(n)/20)+np.arange(n)*.001
        b=pd.DataFrame(dict(close_ms=t,open=c,high=c+.01,low=c-.01,close=c,volume=np.ones(n),quote_volume=c))
        e=pd.DataFrame(dict(first_anchor_ms=[t[500]],break_ms=[t[600]],decision_ms=[t[650]],direction=[1],close=[c[650]],room_decision_pct=[.5]))
        a=attach(b,e);bb=b.copy();bb.loc[bb.close_ms>t[650],['open','high','low','close','quote_volume']]*=10
        pd.testing.assert_frame_equal(a,attach(bb,e));self.assertLess(a.pre_close_ms.iloc[0],t[600]);self.assertLess(a.anchor_close_ms.iloc[0],t[500]);self.assertLessEqual(a.decision_close_ms.iloc[0],t[650]);self.assertTrue(masks(a)['ROOM'].iloc[0])
    def test_missing_room(self):
        e=pd.DataFrame(dict(room_decision_pct=[np.nan],pre_adverse120=[2],pre_extreme=[True],pre_vol_climax60=[4],pre_adverse30=[1],pre_adverse60=[1],pre_adverse240=[2],anchor_adverse120=[1],pre_excursion120=[2],pre_div_recent=[True]));self.assertFalse(masks(e)['ROOM'].iloc[0])
if __name__=='__main__':unittest.main()

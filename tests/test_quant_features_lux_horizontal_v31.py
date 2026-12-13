import unittest
from types import SimpleNamespace
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_v1 import STEP
from engine.live.data.quant_features_lux_horizontal_v31 import pre_features,enrich,select

class V31(unittest.TestCase):
    def fixture(self):
        c=np.r_[np.full(24,101.),np.full(24,99.),np.full(24,98.5),[110.,115.]];b=pd.DataFrame(dict(close_ms=np.arange(1,len(c)+1)*STEP,open=c,high=c*1.002,low=c*.998,close=c,volume=1.,quote_volume=np.r_[np.full(48,100.),np.full(26,10.)]));e=dict(symbol='X',event_id='X:1',signal_ms=73*STEP,asof_ms=72*STEP,pre_close=98.5,focus_center=100.,focus_low=99.8,focus_high=100.2,focus_first_seen_ms=STEP,return_24h_pct=-1.)
        return b,e
    def test_pre_reclaim(self):
        b,e=self.fixture();r=pre_features(b.iloc[:72],SimpleNamespace(**e));self.assertTrue(r['lost_support_pre']);self.assertEqual(r['behavior'],'RECLAIM');self.assertLess(r['volume_ratio_pre_6h'],1.01);self.assertEqual(r['base_hours_3pct'],24)
    def test_post_mutation(self):
        b,e=self.fixture();a=enrich(pd.DataFrame([e]),{'X':b});b.loc[72:,['open','high','low','close']]*=20;z=enrich(pd.DataFrame([e]),{'X':b});pd.testing.assert_frame_equal(a,z)
    def test_short_history(self):
        b,e=self.fixture();r=pre_features(b.iloc[:2],SimpleNamespace(**e));self.assertTrue(np.isnan(r['atr_ratio_6h']));self.assertTrue(np.isnan(r['range_ratio_6h']))
    def test_gap(self):
        b,e=self.fixture();b=b.drop(index=60);r=enrich(pd.DataFrame([e]),{'X':b});self.assertTrue(np.isnan(r.atr_ratio_6h.iloc[0]))
    def test_no_reclaim_before_known(self):
        b,e=self.fixture();e['focus_first_seen_ms']=30*STEP;r=pre_features(b.iloc[:72],SimpleNamespace(**e));self.assertFalse(r['lost_support_pre'])
    def test_cooldown_first(self):
        q=pd.DataFrame(dict(symbol=['X','X','X','Y'],event_id=['a','b','c','d'],signal_ms=[STEP,2*STEP,5*STEP,2*STEP],episode_id=['x','x','y','z']));self.assertEqual(set(select(q,120).event_id),{'a','c','d'});self.assertEqual(set(select(q,-1).event_id),{'a','c','d'})
    def test_episode_order(self):
        b,e=self.fixture();f=dict(e,event_id='X:2',signal_ms=74*STEP,asof_ms=73*STEP,pre_close=110.);q=enrich(pd.DataFrame([f,e]),{'X':b});self.assertEqual(q.episode_id.nunique(),1);self.assertEqual(q.episode_position.tolist(),[1,2])
if __name__=='__main__':unittest.main()

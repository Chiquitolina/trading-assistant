import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_retest_v11 as r
from engine.live.data import quant_features_lux_micro_v1 as v

def fixture():
    # one known resistance, breakout at minute 30; then touch, defense, confirmation, later failure and opposing retest
    t=np.arange(1,61)*v.MIN; c=np.full(60,102.);h=c+.1;l=c-.1
    c[30]=101.1;h[30]=102.;l[30]=100.5
    c[31]=102.;h[31]=102.2;l[31]=101.1
    c[32]=103.;h[32]=103.1;l[32]=102.
    c[33]=99.;h[33]=103.;l[33]=98.9
    c[34]=99.;h[34]=100.5;l[34]=98.8
    c[35]=98.;h[35]=99.;l[35]=97.9
    b=pd.DataFrame(dict(close_ms=t,open=c,high=h,low=l,close=c,volume=1.,quote_volume=100.))
    root=pd.DataFrame([dict(event_id='root',episode_id='ep',level_id='L',family='RANGE',first_anchor_ms=5*v.MIN,level_first_known_ms=10*v.MIN,signal_ms=30*v.MIN,direction=1,low=100.,high=101.,center=100.5,close=102.,rsi_6=60.,rsi_14=55.,volume_ratio=1.,room_pct=.5,period='DEV')]);return root,b
class TestRetest(unittest.TestCase):
    def test_order_and_reverse(self):
        a,b=fixture();e,_=r.scan(a,b,1);z=e.set_index('rule');self.assertEqual(z.loc['TOUCH','decision_ms'],31*v.MIN);self.assertEqual(z.loc['DEFEND','decision_ms'],31*v.MIN);self.assertEqual(z.loc['CONFIRM','decision_ms'],33*v.MIN);self.assertEqual(z.loc['FAIL_RETEST','direction'],-1);self.assertEqual(z.loc['FAIL_RETEST','decision_ms'],35*v.MIN);self.assertEqual(z.loc['FAIL_CONFIRM','decision_ms'],36*v.MIN);self.assertTrue((e.entry_ms>e.decision_ms).all())
    def test_prefix(self):
        a,b=fixture();e,_=r.scan(a,b,1);q,_=r.scan(a,b.iloc[:33],1);pd.testing.assert_frame_equal(e[e.decision_ms<=33*v.MIN].reset_index(drop=True),q.reset_index(drop=True),check_dtype=False)
    def test_3m_partial(self):
        a,b=fixture();a.loc[0,'signal_ms']=31*v.MIN;e,_=r.scan(a,v.aggregate(b,3),3);self.assertTrue((e.loc[e.rule!='BREAK','decision_ms']>=34*v.MIN).all())
    def test_invalid_flow_mask(self):
        f=pd.DataFrame(dict(close_ms=np.arange(1,16)*5*v.MIN,valid=[True]*12+[False,True,True],buy_quote=100.,sell_quote=100.,delta_quote=0.,upper_delta_pct=0.,lower_delta_pct=0.));a=f[['close_ms','valid']].rename(columns={'valid':'strict_valid'});z=r.prepare_flow(f,a,'STRICT');f.loc[12,['buy_quote','sell_quote','delta_quote','upper_delta_pct','lower_delta_pct']]=1e99;zz=r.prepare_flow(f,a,'STRICT');self.assertEqual(z[70*v.MIN]['buy_quote_base'],zz[70*v.MIN]['buy_quote_base']);self.assertTrue(np.isnan(zz[70*v.MIN]['delta3']))
if __name__=='__main__':unittest.main()

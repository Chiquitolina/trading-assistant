import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_v1 import STEP,COLS,pivots,snapshot,scan,validate,compare

class Lux(unittest.TestCase):
    def bars(self,n=90):
        t=np.arange(1,n+1)*STEP;c=100+np.sin(np.arange(n)*np.pi/6)*1.5
        return pd.DataFrame(dict(close_ms=t,open=c,high=c+.1,low=c-.1,close=c,volume=1.,quote_volume=100.))
    def test_prefix(self):
        f=self.bars();a,b=scan(f.iloc[:65]);x,y=scan(f);pd.testing.assert_frame_equal(a.reset_index(drop=True),x[x.asof_ms<=f.close_ms.iloc[64]].reset_index(drop=True));pd.testing.assert_frame_equal(b.reset_index(drop=True),y[y.signal_ms<=f.close_ms.iloc[64]].reset_index(drop=True))
    def test_pivot_confirmation(self):
        f=self.bars();self.assertTrue(pivots(f,'HIGH'));self.assertTrue(all(k[2]==k[0]+2*STEP for k in pivots(f,'HIGH')))
    def test_reference_independence(self):
        f=self.bars();a,_=scan(f);old=a.copy();compare(a,int(f.close_ms.iloc[-1]),101.);compare(a,int(f.close_ms.iloc[-1]),99.);pd.testing.assert_frame_equal(a,old)
    def test_gap(self):
        f=self.bars().drop(index=65);a,b=scan(f);self.assertFalse(a.asof_ms.between(67*STEP,89*STEP).any());self.assertFalse(b.signal_ms.between(67*STEP,90*STEP).any())
    def test_validation(self):
        f=self.bars();f.loc[0,'high']=0;self.assertRaises(ValueError,validate,f)
    def test_break_previous_snapshot(self):
        f=self.bars();f.loc[89,['open','high','low','close']]=[104,104.1,103.9,104];a,b=scan(f);self.assertFalse(b.empty);self.assertTrue((b.signal_ms-b.asof_ms==STEP).all());self.assertTrue((a.known_ms<=a.asof_ms).all())
    def test_chart(self):
        from dashboard.views.quant_features_lux_horizontal_v1_view import chart
        f=self.bars();a,_=scan(f);q=compare(a,90*STEP,101.5);g=chart(f,q,90*STEP,101.5);self.assertGreaterEqual(len(g.data),2)

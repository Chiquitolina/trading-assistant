import unittest
import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal
from engine.live.data.quant_context_history_v1 import build_context, returns, cross_section
from engine.live.data.quant_structure_history_v1 import build_structure, native_at, distances, proxy_zones
from engine.live.data.quant_features_context_v168c import ablation_masks, FEATURES

ORIGIN=1793404800000
STEP=60000

def sample(n=12000):
    t=np.arange(n); c=100+2*np.sin(t/80)+t*.0001
    return np.column_stack([c,c+.1,c-.1,c,np.ones(n),c,np.ones(n)*50])

class ContextStructureTests(unittest.TestCase):
    def test_gap_and_coverage(self):
        self.assertTrue(np.isnan(returns([1.,np.nan,2.],2)[-1]))
        b,m,n,c=cross_section(np.array([[1.,-1.],[np.nan,2.]]),.8)
        self.assertTrue(np.isnan(b[0])); self.assertEqual(b[1],50); self.assertEqual(n.tolist(),[1,2])
    def test_room_direction_and_unknown(self):
        z=[dict(zone_low=95,zone_high=96,center=95.5),dict(zone_low=103,zone_high=104,center=103.5),dict(zone_low=99,zone_high=101,center=100)]
        a,_=distances(z,100,'LONG');b,_=distances(z,100,'SHORT')
        self.assertEqual((a['room_fav_pct'],a['room_adv_pct'],a['inside_count']),(3,4,1));self.assertEqual(b['room_fav_pct'],4)
        self.assertTrue(np.isnan(distances([],100,'LONG')[0]['room_fav_pct']))
    def test_native_asof(self):
        forms=[dict(level_id='x',formation_closed_ts=100),dict(level_id='y',formation_closed_ts=200)]
        self.assertEqual(native_at((forms,{'x':150,'y':300},{}),120),forms[:1]);self.assertEqual(native_at((forms,{'x':150,'y':300},{}),175),[])
    def test_proxy_requires_confirmed_pivot(self):
        a=sample(300);z,_=proxy_zones(a[:3]);self.assertEqual(z,[])
    def test_combined_future_invariance(self):
        a=sample(); ts=ORIGIN+11000*STEP
        f=pd.DataFrame(dict(symbol=['ETHUSDT'],direction=['LONG'],close_ms=[ts]));univ=['BTCUSDT','ETHUSDT']
        def make(grid):return lambda s:grid.copy() if s=='BTCUSDT' else grid*np.array([1.1,1.1,1.1,1.1,1,1.1,1])
        future=a.copy();future[11000:,:4]*=1.4;future[11000:,5]*=1.4
        c=build_context(f,univ,ORIGIN,make(a));d=build_context(f,univ,ORIGIN,make(future));assert_frame_equal(c,d)
        x=build_structure(f,ORIGIN,make(a));y=build_structure(f,ORIGIN,make(future));assert_frame_equal(x,y)
        self.assertTrue(np.isfinite(c.ctx_btc_rolling_return_15m.iloc[0]));self.assertTrue(np.isfinite(c.ctx_regime_relative_volume_4h.iloc[0]));self.assertTrue(np.isfinite(x.str_hll_30m_active_count.iloc[0]))
        self.assertTrue(set(FEATURES)<=set(c)|set(x))
    def test_ablation_masks(self):
        f=pd.DataFrame(dict(rsi_h1=[12,12,np.nan],delta_rsi=[5,5,5],p_exhaustion_24=[1,0,1]));m=list(ablation_masks(f));self.assertEqual(len(m),8);self.assertEqual(m[-1][1].tolist(),[True,False,False]);self.assertEqual(m[0][2].tolist(),[True,True,False])

if __name__=='__main__':unittest.main()

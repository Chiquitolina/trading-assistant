import unittest,tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import scan,aggregate,STEP
from engine.live.data.rsi_pump_divergence_audit_v2 import run
from engine.live.data.rsi_market_history_v351 import make_plan,save_symbol,atomic_json
from dashboard.views.rsi_pump_divergence_view import basic_geometry,apply_geometry_bounds,anchor_geometry,enrich_geometry,make_chart,read_run

def fixture():
    close=np.r_[np.full(65,100.),103,105,102,104,108,106,105,104,103,102,101]
    r=np.r_[np.full(65,50.),86,97,65,72,83,70,61,55,50,45,40]
    bars=np.column_stack([close,close+.1,close-.1,close,np.ones(len(close)),close,r]);ts=(np.arange(len(close))+1)*STEP
    return bars,ts,scan(bars,ts,1)[0]

class GeometryTests(unittest.TestCase):
    def test_basic_and_bounds(self):
        b,t,e=fixture();f=basic_geometry(pd.DataFrame([e]));x=f.iloc[0]
        self.assertAlmostEqual(x.height_wick_pct,100*(108.1/105.1-1));self.assertEqual(x.gap_minutes,3)
        self.assertAlmostEqual(x.slope_wick_pct_min,x.height_wick_pct/3)
        self.assertEqual(len(apply_geometry_bounds(f,{'gap_bars':(3,3)})),1)
        self.assertEqual(len(apply_geometry_bounds(f,{'height_wick_pct':(3,None)})),0)
        with self.assertRaises(ValueError):apply_geometry_bounds(f,{'gap_bars':(5,2)})
    def test_distance_units_3m(self):
        b,t,e=fixture();e.update(tf=3,h1_ms=e['h1_ms']*3,h2_ms=e['h2_ms']*3)
        self.assertEqual(basic_geometry(pd.DataFrame([e])).iloc[0].gap_minutes,9)
    def test_bad_distance(self):
        b,t,e=fixture();e['gap_bars']=5
        with self.assertRaises(ValueError):basic_geometry(pd.DataFrame([e]))
    def test_advanced(self):
        b,t,e=fixture();g=anchor_geometry(b,t,e)
        self.assertAlmostEqual(g['height_close_pct'],100*(108/105-1));self.assertAlmostEqual(g['first_impulse_pct'],100*(105.1/99.9-1))
        self.assertAlmostEqual(g['second_impulse_pct'],100*(108.1/101.9-1));self.assertAlmostEqual(g['impulse_ratio'],g['second_impulse_pct']/g['first_impulse_pct'])
        j=e['h1_i'];tr=np.mean([max(b[k,1]-b[k,2],abs(b[k,1]-b[k-1,3]),abs(b[k,2]-b[k-1,3])) for k in range(j-14,j)])
        self.assertAlmostEqual(g['height_wick_tr14'],3/tr)
    def test_future_and_stage_independence(self):
        b,t,e=fixture();g=anchor_geometry(b,t,e);k=e['h2_i'];b[k+1:]*=50
        self.assertEqual(g,anchor_geometry(b,t,e));self.assertEqual(g,anchor_geometry(b[:k+1],t[:k+1],e))
        f=dict(e,signal_i=k+1,close_ms=int(t[k+1]));self.assertEqual(g,anchor_geometry(b,t,f))
    def test_mismatch(self):
        b,t,e=fixture();e['h2_price']+=1
        with self.assertRaises(ValueError):anchor_geometry(b,t,e)
    def test_unknowns(self):
        f=pd.DataFrame({'x':[np.nan,0.,-1.,2.]})
        self.assertEqual(len(apply_geometry_bounds(f,{'x':(None,None)})),4)
        self.assertEqual(apply_geometry_bounds(f,{'x':(-1.,0.)}).x.tolist(),[0.,-1.])
        self.assertEqual(len(basic_geometry(pd.DataFrame())),0)
    def test_chart_close_overlay_is_causal(self):
        b,t,e=fixture();f=make_chart(b,dict(origin_ms=0),e,show_close_anchors=True)
        line=next(x for x in f.data if x.name=='Cierres H1/H2');self.assertEqual(list(line.y),[105.,108.]);self.assertEqual(max(f.data[0].x).timestamp()*1000,e['close_ms'])
    def test_full_existing_run(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);plan=make_plan('2020-01-01','2020-01-02',['BTCUSDT']);atomic_json(p/'plan.json',plan)
            b,t,e=fixture();g=np.tile(b[0],(2880,1));g[1440:1440+len(b)]=b;save_symbol(p,plan,'BTCUSDT',g,[],[])
            s=run(p,p/'out',tfs=(1,));before=(p/'out'/'signals.csv').read_bytes();_,_,ev,post,_=read_run(p/'out',p)
            x=enrich_geometry(basic_geometry(ev),p,plan);self.assertEqual(set(x.event_id),set(ev.event_id));self.assertEqual(len(x),len(ev));self.assertTrue(x.height_close_pct.notna().all());self.assertEqual((p/'out'/'signals.csv').read_bytes(),before)
if __name__=='__main__':unittest.main()

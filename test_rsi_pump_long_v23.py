import unittest,tempfile,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import Rules,STEP,scan
from engine.live.data.rsi_dump_divergence_v23 import scan_long,excursions_long
from engine.live.data.rsi_pump_divergence_audit_v2 import run
from engine.live.data.rsi_pump_matrix_v22 import run as matrix,profiles
from engine.live.data.rsi_market_history_v351 import make_plan,save_symbol,atomic_json
from dashboard.views.rsi_pump_divergence_view import make_chart,anchor_geometry,basic_geometry,read_run
from test_rsi_pump_divergence_v2 import fixture

def long_fixture():
    b,t=fixture();g=b.copy();g[:,0]=200-b[:,0];g[:,1]=200-b[:,2];g[:,2]=200-b[:,1];g[:,3]=200-b[:,3];g[:,6]=100-b[:,6];return g,t

class LongTests(unittest.TestCase):
    def test_inverse(self):
        b,t=long_fixture();e=scan_long(b,t,3,Rules(extreme=95));self.assertEqual([x['stage'] for x in e],['FORMATION','CONFIRM_1','REJECTION','CONFIRM_2']);f=e[0];self.assertEqual(f['direction'],'LONG');self.assertEqual(f['h1_rsi'],3);self.assertEqual(f['delta_rsi'],14);self.assertAlmostEqual(f['pump_pct'],100*(1-b[28,2]/b[int(f['base_ms']//(3*STEP))-1,1]));self.assertAlmostEqual(f['extension_pct'],100*(1-b[28,2]/b[25,2]));self.assertEqual(scan_long(b,t,3,Rules(extreme=98)),[]);self.assertEqual(scan_long(b,t,3,Rules(pump=10)),[])
    def test_future(self):
        b,t=long_fixture();all=scan_long(b,t,3)
        for n in range(25,len(b)+1):self.assertEqual(scan_long(b[:n],t[:n],3),[x for x in all if x['signal_i']<n])
    def test_invalid_and_gap(self):
        b,t=long_fixture();b[29,2]=80;self.assertEqual([x['stage'] for x in scan_long(b,t,3)[:2]],['FORMATION','INVALIDATED']);b[29]=np.nan;self.assertEqual([x['stage'] for x in scan_long(b,t,3)],['FORMATION','GAP'])
    def test_excursion(self):
        b=np.array([[100,104,98,103,1,1,50],[103,105,101,102,1,1,50]],float);q=excursions_long(b,0,0,2*STEP,0,(1,2,3));self.assertAlmostEqual(q[0]['mfe_pct'],4);self.assertAlmostEqual(q[0]['mae_pct'],2);self.assertAlmostEqual(q[1]['return_pct'],2);self.assertEqual(q[2]['status'],'CENSORED')
    def test_geometry_chart(self):
        b,t=long_fixture();b=np.vstack([np.tile(b[0],(60,1)),b]);t=np.arange(1,len(b)+1)*STEP;e=scan_long(b,t,1)[0];a=anchor_geometry(b,t,e);self.assertGreater(a['height_wick_tr14'],0);self.assertGreater(a['first_impulse_pct'],0);self.assertAlmostEqual(basic_geometry(pd.DataFrame([e])).iloc[0].height_wick_pct,e['extension_pct']);f=make_chart(b,dict(origin_ms=0),e);self.assertEqual(list(f.data[3].text),['L1','L2']);self.assertEqual(max(f.data[0].x).timestamp()*1000,e['close_ms'])
    def test_runner_matrix(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);plan=make_plan('2020-01-01','2020-01-02',['BTCUSDT']);atomic_json(p/'plan.json',plan);b,_=long_fixture();g=np.tile(b[0],(2880,1));g[1440:1440+len(b)]=b;save_symbol(p,plan,'BTCUSDT',g,[],[])
            s=run(p,p/'long',tfs=(1,),direction='LONG');self.assertEqual(s['direction'],'LONG');self.assertGreater(s['event_count'],0);_,_,ev,post,_=read_run(p/'long',p);self.assertTrue(ev.event_id.str.startswith('LONG:').all());self.assertTrue(ev.direction.eq('LONG').all());m=matrix([p/'long'],p/'matrix',profiles((2,),(95,),(3,),(.1,),((2,20),)),(5,),min_dev=1,min_check=1);self.assertEqual(m['direction'],'LONG');f=pd.read_csv(p/'matrix/matrix.csv');self.assertTrue(f.rsi_max.eq(5).all());self.assertGreater(len(f),0)
            run(p,p/'short',tfs=(1,),direction='SHORT');self.assertNotIn('direction',json.loads((p/'short/summary.json').read_text()));from engine.live.data.rsi_pump_matrix_v22 import read_inputs
            with self.assertRaises(ValueError):read_inputs([p/'long',p/'short'],(5,),1)
if __name__=='__main__':unittest.main()

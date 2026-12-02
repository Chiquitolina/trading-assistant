import unittest,tempfile
from pathlib import Path
import numpy as np
from engine.live.data.rsi_pump_divergence_v2 import *
from engine.live.data.rsi_pump_divergence_audit_v2 import annotate,run
from dashboard.views.rsi_pump_divergence_view import make_chart,read_run
from engine.live.data.rsi_market_history_v351 import make_plan,save_symbol,atomic_json

def fixture():
    close=np.r_[np.full(24,100.),103,105,102,104,108,106,105,104,103,102,101]
    r=np.r_[np.full(24,50.),86,97,65,72,83,70,61,55,50,45,40]
    bars=np.column_stack([close,close+.1,close-.1,close,np.ones(len(close)),close,r]);ts=(np.arange(len(close))+1)*3*STEP
    return bars,ts

class PumpTests(unittest.TestCase):
    def test_formation_confirm_rejection(self):
        b,t=fixture();e=scan(b,t,3);self.assertEqual([x['stage'] for x in e],['FORMATION','CONFIRM_1','REJECTION','CONFIRM_2']);self.assertEqual(e[0]['h1_i'],25);self.assertEqual(e[0]['h2_i'],28);self.assertEqual(e[0]['delta_rsi'],14)
    def test_future_independence(self):
        b,t=fixture();full=scan(b,t,3)
        for n in range(27,len(b)+1):self.assertEqual(scan(b[:n],t[:n],3),[x for x in full if x['signal_i']<n])
    def test_invalidated(self):
        b,t=fixture();b[29,1]=110;e=scan(b,t,3);self.assertEqual([x['stage'] for x in e[:2]],['FORMATION','INVALIDATED']);self.assertNotIn('CONFIRM_2',[x['stage'] for x in e])
    def test_gap(self):
        b,t=fixture();b[27]=np.nan;self.assertEqual(scan(b,t,3),[])
    def test_gap_after(self):
        b,t=fixture();b[29]=np.nan;self.assertEqual([x['stage'] for x in scan(b,t,3)],['FORMATION','GAP'])
    def test_pump_floor(self):
        b,t=fixture();self.assertEqual(scan(b,t,3,Rules(pump=20)),[])
    def test_delta_floor(self):
        b,t=fixture();self.assertEqual(scan(b,t,3,Rules(delta=30)),[])
    def test_aggregate(self):
        b,_=fixture();a,t=aggregate(b,0,3);self.assertEqual(t[0],3*STEP);self.assertEqual(len(a),len(b)//3);np.testing.assert_equal(a[0,:6],[100,100.1,99.9,100,3,300]);self.assertTrue(np.isnan(a[0,6]))
    def test_alignment_gap(self):
        b,_=fixture();b[3]=np.nan;a,t=aggregate(b,STEP,3);self.assertEqual(t[0],6*STEP);self.assertTrue(np.isnan(a[0]).all())
    def test_wilder(self):
        r=wilder(np.r_[np.arange(1.,10.),np.nan,np.ones(8)]);self.assertEqual(r[6],100);self.assertTrue(np.isnan(r[15]));self.assertEqual(r[16],50)
    def test_1m_preserve(self):
        b,_=fixture();a,t=aggregate(b,0,1);np.testing.assert_equal(a,b)
    def test_excursions(self):
        b,_=fixture();q=excursions(b,0,28*STEP,len(b)*STEP);self.assertEqual(q[0]['entry_price'],108);self.assertAlmostEqual(q[0]['mfe_pct'],100*.1/108);self.assertEqual(q[-1]['status'],'CENSORED');self.assertEqual(excursions(b,0,28*STEP,len(b)*STEP,1)[0]['entry_price'],106)
    def test_tail(self):
        b,_=fixture();q=excursions(b,0,len(b)*STEP,len(b)*STEP);self.assertEqual(len(q),len(HORIZONS));self.assertTrue(all(x['status']=='CENSORED' for x in q))
    def test_confluence_no_future(self):
        b,_=fixture();e=[dict(tf=3,stage='FORMATION',close_ms=9*STEP,h1_ms=3*STEP,h2_ms=9*STEP),dict(tf=1,stage='FORMATION',close_ms=10*STEP,h1_ms=7*STEP,h2_ms=10*STEP)];annotate('BTCUSDT',e,b,dict(origin_ms=0));self.assertFalse(e[0]['confluence_1m_5min']);self.assertIsNone(e[0]['prior_1m_formation_age_min'])
    def test_chart_blind(self):
        b,_=fixture();a,t=aggregate(b,0,1);e=scan(a,t,1,Rules(pump=2)) # needs 60 bars prior
        b=np.vstack([np.tile(b[0],(60,1)),b]);a,t=aggregate(b,0,1);e=scan(a,t,1)[0];f=make_chart(b,dict(origin_ms=0),e);self.assertEqual(max(f.data[0].x).timestamp()*1000,e['close_ms']);f=make_chart(b,dict(origin_ms=0),e,show_post=True);self.assertGreater(max(f.data[0].x).timestamp()*1000,e['close_ms'])
    def test_real_wilder_3m_rearm(self):
        c=np.r_[np.full(35,100.),np.arange(101.,111.),108.,107.,109.,111.,112.,110.,109.,108.,107.]
        x=np.repeat(c,3);g=np.column_stack([x,x+.1,x-.1,x,np.ones(len(x)),x,np.ones(len(x))*50]);a,t=aggregate(g,0,3);e=scan(a,t,3)
        formations=[z for z in e if z['stage']=='FORMATION'];self.assertEqual([z['h1_i'] for z in formations],[44,44]);self.assertEqual([z['h2_i'] for z in formations],[48,49]);self.assertIn('INVALIDATED',[z['stage'] for z in e]);self.assertIn('CONFIRM_2',[z['stage'] for z in e])
    def test_runner(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);plan=make_plan('2020-01-01','2020-01-02',['BTCUSDT']);atomic_json(p/'plan.json',plan)
            b,t=fixture();g=np.tile(b[0],(2880,1));g[1440:1440+len(b)]=b;save_symbol(p,plan,'BTCUSDT',g,[],[]);s=run(p,p/'out',tfs=(1,3));self.assertGreater(s['event_count'],0);s2,_,ev,post,_=read_run(p/'out',p);self.assertEqual(s,s2);self.assertEqual(len(ev),s['event_count']);self.assertGreater(len(post),0)
            with self.assertRaises(FileExistsError):run(p,p/'out',tfs=(1,3))
if __name__=='__main__':unittest.main()

import unittest
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v33 as v


def minute(rows,start=0):
    return v.validate_minute(pd.DataFrame([[start+(i+1)*v.MIN,*x,10.,1000.] for i,x in enumerate(rows)],columns=v.v1.COLS))

def event(**kw):
    d=dict(event_id='S:0',symbol='S',signal_ms=0,asof_ms=-v.v1.STEP,focus_low=99,focus_high=101,volume_ratio=8,episode_id='S:0');d.update(kw);return d

class V33(unittest.TestCase):
    def test_new_rules_exact_boundaries(self):
        rows=[]
        for i,(vol,ret,base,beh) in enumerate([(6,3,3,'OTHER'),(20,4,6,'OTHER'),(8,2,4,'OTHER'),(8,3,8,'OTHER'),(8,3,3,'RECLAIM'),(20.1,3,3,'OTHER')]):
            rows.append(dict(event_id=str(i),volume_ratio=vol,signal_return_pct=ret,base_hours_3pct=base,behavior=beh,focus_age_hours=24,range_6h_pct=3,atr_ratio_6h=1,volume_ratio_pre_6h=1))
        q=v.cohorts(pd.DataFrame(rows));self.assertEqual(len(q),12);self.assertEqual(set(q['NEW_A'].event_id),{'1','2','3'});self.assertEqual(set(q['NEW_B'].event_id),{'1','3'});self.assertEqual(set(q['NEW_C'].event_id),{'1','2'})
    def test_confirm_next_open(self):
        b=minute([(100,101,99,100),(100,103,99,102)]);e=v.entries(pd.DataFrame([event()]),b,'CONFIRM').iloc[0];self.assertEqual(e.entry_ms,0);self.assertEqual(v.path_record(b,e.entry_ms)['entry'],100)
    def test_retest_no_future_confirmation(self):
        b=minute([(102,103,101.5,102),(102,103,100,100.5),(100.5,102,100,101.5),(105,106,104,105)]);q=pd.DataFrame([event()]);self.assertEqual(v.entries(q,b,'RETEST').iloc[0].entry_ms,3*v.MIN);self.assertEqual(v.path_record(b,3*v.MIN)['entry'],105);self.assertNotEqual(v.entries(q,b.iloc[:2],'RETEST').iloc[0].status,'OK')
    def test_retest_invalidated(self):
        b=minute([(102,103,98,98.5),(100,104,99,103)]);self.assertEqual(v.entries(pd.DataFrame([event()]),b,'RETEST').iloc[0].status,'INVALIDATED')
    def test_gap_and_dual_hit(self):
        b=minute([(100,106,96,102),(102,103,100,102)]);p=v.path_record(b,0);net,du,amb,reason,raw=v.trade_grid(p,1,0,0);self.assertTrue(amb[19,13]);self.assertAlmostEqual(net[19,13],-3.5);self.assertEqual(reason[19,13],'SL')
        b=minute([(100,101,99,100),(94,95,93,94)]);net,du,amb,reason,raw=v.trade_grid(v.path_record(b,0),2,0,0);self.assertAlmostEqual(net[19,13],-6);self.assertEqual(du[19,13],2)
    def test_ordered_minute_path(self):
        b=minute([(100,106,99,105),(105,106,95,96)]);net,du,amb,reason,raw=v.trade_grid(v.path_record(b,0),2,0,0);self.assertAlmostEqual(net[19,13],5);self.assertEqual(du[19,13],1);self.assertFalse(amb[19,13])
    def test_time_exit_costs(self):
        b=minute([(100,100.1,99.9,100)]);net,*_=v.trade_grid(v.path_record(b,0),1,4,1);self.assertAlmostEqual(net[19,19],-.09995,places=4)
    def test_missing_minute(self):
        b=minute([(100,101,99,100)]*3).drop(index=1);p=v.path_record(b,0);self.assertEqual(p['n'],1);self.assertIsNone(v.trade_grid(p,2))
    def test_portfolio_priorities_not_returns(self):
        t=pd.DataFrame([dict(event_id='a',symbol='A',entry_ms=0,exit_ms=2,priority=8,net_pct=-1),dict(event_id='b',symbol='B',entry_ms=0,exit_ms=2,priority=4,net_pct=50),dict(event_id='c',symbol='C',entry_ms=2,exit_ms=3,priority=2,net_pct=2)]);r,e,l=v.portfolio(t,1,100);self.assertEqual(e.event_id.tolist(),['a','c']);self.assertAlmostEqual(r['end_equity'],100.98);self.assertEqual(r['omitted'],1)
    def test_early_prefix_invariance(self):
        t=v.v1.STEP;d=pd.DataFrame([dict(asof_ms=t,memory_id='L',first_seen_ms=t,high=101,low=99,center=100)]);b30=pd.DataFrame({'close_ms':[t,t*2],'close':[100,90]});b1=minute([(100,101,99,100),(100,103,100,102),(102,103,101,102)],start=t)
        with patch.object(v.v2,'scan',return_value=(d,None)):
            a=v.early_events('S',b30,b1,t,t*2);b=v.early_events('S',b30.iloc[:1],b1.iloc[:2],t,t*2);pd.testing.assert_frame_equal(a,b);self.assertEqual(a.iloc[0].signal_ms,t+2*v.MIN);self.assertTrue(np.isnan(a.iloc[0].volume_ratio))
    def test_reconcile(self):
        b=minute([(100,101,99,100)]*30);r=pd.DataFrame([[30*v.MIN,100,101,99,100,300,30000]],columns=v.v1.COLS);self.assertEqual(v.reconcile_30m(b,r)['matched'],1);r.loc[0,'high']=103;self.assertEqual(v.reconcile_30m(b,r)['mismatch'],1)

if __name__=='__main__':unittest.main()

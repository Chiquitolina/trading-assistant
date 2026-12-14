import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v34 as v
from engine.live.data import quant_features_lux_short_v1_matrix as sm

class V34(unittest.TestCase):
    def bars(self,step=60000):
        return pd.DataFrame(dict(close_ms=np.arange(1,7)*step,open=[100,100,94,101,100,100],high=[101,106,96,102,101,101],low=[99,94,93,99,99,99],close=[100,101,95,100,100,100],volume=1.,quote_volume=100.))
    def test_long_grid_legacy(self):
        b=self.bars();a=v.v33.trade_grid(v.v33.path_record(b,0,6),6);z=v.grid(v.path(b,0,60000,6,'LONG'),6,'LONG',4,1,10)
        np.testing.assert_allclose(a[0],z[0]);np.testing.assert_array_equal(a[1],z[3]);np.testing.assert_array_equal(a[2],z[4]);np.testing.assert_allclose(a[4],z[6]);self.assertTrue(np.all(z[2]<=z[0]))
    def test_short_grid_legacy(self):
        b=self.bars(1800000);a=sm.grid(sm.path(b,0),180);z=v.grid(v.path(b,0,1800000,6,'SHORT'),6,'SHORT',4,1,10);np.testing.assert_allclose(a[0],z[0]);np.testing.assert_allclose(a[1],z[1]);np.testing.assert_array_equal(a[2],z[4])
    def test_gap_blocks(self):
        b=self.bars().drop(2);self.assertIsNone(v.grid(v.path(b,0,60000,6,'LONG'),6,'LONG',4,1,10))
    def test_retest_causal(self):
        b=self.bars();r=SimpleNamespace(signal_ms=0,focus_low=99,focus_high=99.5);self.assertEqual(v.retest(b,r,'LONG'),60000);b.loc[0,'close']=98;self.assertIsNone(v.retest(b,r,'LONG'))
    def test_weighted(self):
        a=pd.DataFrame([dict(side='LONG',period='a',selected=2,evaluable=2,mean_pct=2.,positive_pct=100),dict(side='LONG',period='b',selected=8,evaluable=8,mean_pct=-1.,positive_pct=50)])
        z=v.aggregate(a,['side'],{'LONG':['a','b']}).iloc[0];self.assertAlmostEqual(z.mean_pct,-.4);self.assertEqual(z.positive_periods,1);self.assertTrue(z.complete);self.assertFalse(v.aggregate(a,['side'],{'LONG':['a','b','c']}).iloc[0].complete)
    def test_retest_no_entry_count(self):
        a=pd.DataFrame([dict(side='LONG',period='a',selected=2,evaluable=1,no_entry=1,mean_pct=2.,positive_pct=100)]);self.assertTrue(v.aggregate(a,['side'],{'LONG':['a']}).iloc[0].complete)
    def test_duplicate_period_block(self):
        with self.assertRaises(ValueError):v.assert_periods([dict(side='LONG',start_ms=0,end_ms=10),dict(side='LONG',start_ms=5,end_ms=15)])
    def trades(self):
        return pd.DataFrame([dict(event_id='a',side='LONG',symbol='A',signal_ms=0,entry_ms=0,exit_ms=10,priority=3.,net_pct=-10.),dict(event_id='b',side='SHORT',symbol='B',signal_ms=0,entry_ms=0,exit_ms=10,priority=2.,net_pct=20.),dict(event_id='c',side='SHORT',symbol='C',signal_ms=10,entry_ms=10,exit_ms=20,priority=1.,net_pct=10.)])
    def test_portfolio_causal(self):
        p,t,o,l=v.portfolio(self.trades(),1,1000);self.assertEqual(list(t.event_id),['a','c']);self.assertEqual(list(o.omission),['SLOTS']);self.assertAlmostEqual(p['end_equity'],990);self.assertAlmostEqual(p['book_drawdown_pct'],-10)
        d=self.trades();d.loc[1,'net_pct']=99.;p,t,o,l=v.portfolio(d,1,1000);self.assertEqual(list(t.event_id),['a','c'])
    def test_portfolio_same_symbol(self):
        d=self.trades();d.loc[1,'symbol']='A';p,t,o,l=v.portfolio(d,2,1000);self.assertEqual(list(o.omission),['SAME_SYMBOL'])
    def test_portfolio_duplicate_and_future(self):
        d=self.trades();d.loc[0,'signal_ms']=1
        with self.assertRaises(ValueError):v.portfolio(d,1)
        d=self.trades();d=pd.concat([d,d.iloc[:1]])
        with self.assertRaises(ValueError):v.portfolio(d,1)
    def test_portfolio_stress_and_fixed(self):
        p,_,_,_=v.portfolio(self.trades(),1,1000,False,10);self.assertLess(p['end_equity'],990)
    def test_prepared_blocks_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'summary.json').write_text(json.dumps(dict(version=v.v33.VERSION,kind='MINUTES',phase='BLOCKED',plan={})))
            with self.assertRaises(ValueError):v.prepared_info(p,p,{'plan':{'start_ms':0,'end_ms':1}},['X'])
    def test_integration_synthetic(self):
        # Real invocation on a tiny, explicitly synthetic parent. No network.
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'parent';p.mkdir();out=p.parent/'result';t=60*60000
            b=pd.DataFrame(dict(close_ms=np.arange(1,8)*1800000,open=100.,high=103.,low=99.,close=102.,volume=1.,quote_volume=100.));b.to_csv(p/'X_bars.csv.gz',index=False)
            e=pd.DataFrame([dict(event_id='X:1',symbol='X',signal_ms=t,asof_ms=t-1800000,focus_first_seen_ms=0,focus_last_seen_ms=t-1800000,volume_ratio=8.,focus_age_hours=26.,range_6h_pct=2.,atr_ratio_6h=.5,volume_ratio_pre_6h=.5,behavior='OTHER',signal_return_pct=3.,base_hours_3pct=3,episode_id='X:1',focus_low=98.,focus_high=101.)]);e.to_csv(p/'events.csv.gz',index=False)
            m=dict(version=v.v31.VERSION,runner_version=v.v32.VERSION,phase='COMPLETE',plan=dict(start_ms=t,end_ms=t+1800000),symbols=['X'],events=1,hashes={n:v.v32.hashfile(p/n) for n in ['events.csv.gz','X_bars.csv.gz']});v.v32.write_json(p/'summary.json',m)
            a=SimpleNamespace(run=str(p),out=str(out),rules=['NEW_B','NEW_C'],horizons=[30,60],ref_h=60,tp=2.,sl=2.,prepared=None,mode='CONFIRM',population='ALL',cooldown=120,fee=4.,slip=1.,stress=10.)
            v.run(a);q=v.checked(out,v.manifest(out),'matrix.csv');self.assertEqual(len(q),1600);self.assertEqual(len(v.checked(out,v.manifest(out),'reference_trades.csv.gz')),2);self.assertTrue(q.evaluable.eq(1).all())
            # 1m execution against a COMPLETE synthetic preparation manifest.
            prep=p.parent/'minutes';(prep/'minutes').mkdir(parents=True);b=pd.DataFrame(dict(close_ms=t+np.arange(1,121)*60000,open=100.,high=103.,low=99.,close=102.,volume=1.,quote_volume=100.));path=prep/'minutes'/'X_1m.csv.gz';b.to_csv(path,index=False)
            pm=dict(version=v.v33.VERSION,kind='MINUTES',phase='COMPLETE',plan=dict(parent_sha256=v.digest(p),start_ms=t,end_ms=t+1800000,symbols=['X'],reconciliation_policy='TEST'),records=[dict(symbol='X',full=True,reconciliation=dict(blocking_mismatch=0,missing_groups=0,details=[]),hashes={path.name:v.v32.hashfile(path)})]);v.v32.write_json(prep/'summary.json',pm)
            a.prepared=str(prep);a.out=str(p.parent/'result1m');a.horizons=[1,60];v.run(a);r=Path(a.out);rm=v.manifest(r);tr=v.portfolio_inputs([(r,rm,dict(path=p),'NEW_B')],[(t,t+1800000)]);self.assertEqual(len(tr),1);self.assertEqual(v.portfolio(tr,1)[0]['executed'],1)
if __name__=='__main__':unittest.main()

import unittest
import tempfile
import json
from pathlib import Path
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

class ReconciliationV331(unittest.TestCase):
    def pair(self,actual=.02629,parent=.02630):
        b=minute([(actual,.027,.024,.026)]*30)
        r=pd.DataFrame([[30*v.MIN,parent,.027,.024,.026,300,30000]],columns=v.v1.COLS)
        return b,r
    def test_floki_reported_values(self):
        for a,p in [(.02629,.02630),(.02426,.02425),(.02418,.02417)]:
            b,r=self.pair(a,p);rec=v.reconcile_30m(b,r)
            self.assertEqual((rec['matched'],rec['mismatch'],rec['accepted_open_only'],rec['blocking_mismatch']),(0,1,1,0))
            self.assertEqual(rec['details'][0]['fields'],['open']);self.assertEqual(rec['details'][0]['values']['open'],{'minute':a,'parent':p})
            v.require_reconciliation('FLOKI',True,rec);self.assertEqual(b.open.iloc[0],a)
    def test_large_open_audited(self):
        b,r=self.pair(.026,.0263);rec=v.reconcile_30m(b,r)
        self.assertEqual((rec['accepted_open_only'],rec['open_only_over_5bps'],rec['blocking_mismatch']),(1,1,0))
        self.assertTrue(rec['details'][0]['review_over_5bps']);v.require_reconciliation('S',True,rec)
        self.assertEqual(b.open.iloc[0],.026);self.assertEqual(r.open.iloc[0],.0263)
    def test_2z_reported_six_open_pairs(self):
        pairs=[(.05353,.05351),(.05397,.054),(.05305,.05303),(.04696,.04695),(.04674,.04675),(.04568,.04567)]
        b=minute([(a,.056,.044,.05) for a,p in pairs for _ in range(30)])
        r=pd.DataFrame([[(i+1)*v.v1.STEP,p,.056,.044,.05,300,30000] for i,(a,p) in enumerate(pairs)],columns=v.v1.COLS)
        rec=v.reconcile_30m(b,r);self.assertEqual((rec['groups'],rec['accepted_open_only'],rec['open_only_over_5bps'],rec['blocking_mismatch']),(6,6,1,0));self.assertAlmostEqual(rec['max_abs_accepted_open_bps'],5.555555555556424)
        self.assertEqual([d['review_over_5bps'] for d in rec['details']],[False,True,False,False,False,False]);v.require_reconciliation('2ZUSDT',True,rec)
    def test_open_outside_shared_range_blocked(self):
        b,r=self.pair(.02629,.028);rec=v.reconcile_30m(b,r)
        self.assertEqual(rec['blocking_mismatch'],1);self.assertEqual(rec['accepted_open_only'],0)
        with self.assertRaises(ValueError):v.require_reconciliation('S',True,rec)
    def test_migrate_v331_exact_plan_and_hash(self):
        with tempfile.TemporaryDirectory() as d:
            pp=Path(d)/'plan.json';old=dict(runner_sha256=v.V331_RUNNER_SHA256,reconciliation_policy=v.V331_POLICY,parent='A',symbols=['S']);new=dict(old,runner_sha256='NEW',reconciliation_policy=v.RECON_POLICY)
            v.v32.write_json(pp,old)
            with self.assertRaises(ValueError):v.upgrade_plan(pp,new,False)
            with self.assertRaises(ValueError):v.upgrade_plan(pp,dict(new,symbols=['B']),True)
            v.v32.write_json(pp,dict(old,runner_sha256='unknown'))
            with self.assertRaises(ValueError):v.upgrade_plan(pp,new,True)
            v.v32.write_json(pp,old);v.upgrade_plan(pp,new,True)
            self.assertEqual(json.loads(pp.read_text()),new);self.assertEqual(json.loads(pp.with_name('plan_v331_original.json').read_text()),old)
    def test_resume_v331_with_open_review(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'parent';root.mkdir();out=Path(d)/'out';out.mkdir();folder=out/'minutes';folder.mkdir()
            start=v.v32.DAY;end=start+v.v1.STEP;lo=0;hi=end+2940*v.MIN
            b=minute([(100,101,99,100)]*(hi//v.MIN));ref=pd.DataFrame([[t,100,101,99,100,300,30000] for t in range(v.v1.STEP,hi+1,v.v1.STEP)],columns=v.v1.COLS)
            manifest=dict(symbols=['AUSDT','BUSDT'],plan=dict(start_ms=start,end_ms=end));(root/'summary.json').write_text('{}')
            args=SimpleNamespace(run=str(root),out=str(out),max_new=1,early=False,rules=['NEW_A'],symbols=None,input_dir=None,upgrade_checkpoint=True)
            plan=dict(version=v.VERSION,parent=str(root.resolve()),parent_sha256=v.v32.hashfile(root/'summary.json'),runner_sha256=v.V331_RUNNER_SHA256,reconciliation_policy=v.V331_POLICY,rules=['NEW_A'],symbols=manifest['symbols'],start_ms=start,end_ms=end,lo_ms=lo,hi_ms=hi,early=False,input_dir=None)
            v.v32.write_json(out/'plan.json',plan);path=folder/'AUSDT_1m.csv.gz';b.to_csv(path,index=False);hash0=v.v32.hashfile(path)
            old_rec=dict(policy=v.V331_POLICY,matched=len(ref),mismatch=0)
            v.v32.write_json(folder/'AUSDT.json',dict(symbol='AUSDT',bars=len(b),full=True,reconciliation=old_rec,legacy_reconciliation={'matched':len(ref),'mismatch':0},hashes={path.name:hash0}))
            events=pd.DataFrame({'symbol':['AUSDT','BUSDT']});b2=b.copy();b2.loc[0,'open']=100.06
            with patch.object(v,'parent',return_value=(manifest,events)),patch.object(v,'cohorts',return_value={'NEW_A':events}),patch.object(v,'checked',return_value=ref),patch.object(v,'load_minute',return_value=b2) as download:
                v.prepare(args);download.assert_called_once_with('BUSDT',lo,hi,None)
            m=json.loads((out/'summary.json').read_text());self.assertEqual(m['phase'],'COMPLETE');self.assertEqual(v.v32.hashfile(path),hash0);self.assertEqual(m['records'][0]['v331_reconciliation'],old_rec);self.assertIn('legacy_reconciliation',m['records'][0]);self.assertEqual(m['open_audit_totals']['open_only_over_5bps'],1);self.assertAlmostEqual(m['open_audit_totals']['max_abs_accepted_open_bps'],6.)
    def test_non_open_blocked(self):
        for c,delta in [('high',.001),('low',-.001),('close',.0001),('quote_volume',100)]:
            b,r=self.pair();r.loc[0,c]+=delta;rec=v.reconcile_30m(b,r)
            self.assertEqual(rec['accepted_open_only'],0);self.assertEqual(rec['blocking_mismatch'],1);self.assertIn(c,rec['details'][0]['fields'])
    def test_missing_boundary_and_interior_blocked(self):
        b,r=self.pair()
        for ix in (0,14,29):
            full,rec=v.audit_minute_shard(b.drop(index=ix),r,0,30*v.MIN)
            self.assertFalse(full);self.assertEqual(rec['missing_groups'],1)
            with self.assertRaises(ValueError):v.require_reconciliation('S',full,rec)
    def test_parent_overlap_and_extra_post(self):
        b,r=self.pair();extra=b.copy();extra.close_ms+=30*v.MIN
        full,rec=v.audit_minute_shard(pd.concat([b,extra]),r,0,60*v.MIN)
        self.assertTrue(full);self.assertEqual(rec['expected_groups'],1);self.assertEqual(rec['missing_groups'],0)
    def test_migrate_only_exact_legacy_plan(self):
        with tempfile.TemporaryDirectory() as d:
            pp=Path(d)/'plan.json';old={'runner_sha256':v.LEGACY_RUNNER_SHA256,'parent':'A','symbols':['S']};new=dict(old,runner_sha256='NEW',reconciliation_policy=v.RECON_POLICY)
            v.v32.write_json(pp,old)
            with self.assertRaises(ValueError):v.upgrade_plan(pp,new,False)
            with self.assertRaises(ValueError):v.upgrade_plan(pp,dict(new,parent='B'),True)
            v.upgrade_plan(pp,new,True);self.assertEqual(json.loads(pp.read_text()),new);self.assertEqual(json.loads(pp.with_name('plan_v33_original.json').read_text()),old)
            v.upgrade_plan(pp,new,False)
    def test_prepare_resume_revalidates_without_redownload(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'parent';root.mkdir();out=Path(d)/'out';out.mkdir();folder=out/'minutes';folder.mkdir()
            start=v.v32.DAY;end=start+v.v1.STEP;lo=0;hi=end+2940*v.MIN
            b=minute([(100,101,99,100)]*(hi//v.MIN));ref=pd.DataFrame([[t,100,101,99,100,300,30000] for t in range(v.v1.STEP,hi+1,v.v1.STEP)],columns=v.v1.COLS)
            manifest=dict(symbols=['AUSDT','BUSDT'],plan=dict(start_ms=start,end_ms=end));(root/'summary.json').write_text('{}')
            args=SimpleNamespace(run=str(root),out=str(out),max_new=1,early=False,rules=['NEW_A'],symbols=None,input_dir=None,upgrade_checkpoint=True)
            plan=dict(version=v.VERSION,parent=str(root.resolve()),parent_sha256=v.v32.hashfile(root/'summary.json'),runner_sha256=v.LEGACY_RUNNER_SHA256,rules=['NEW_A'],symbols=manifest['symbols'],start_ms=start,end_ms=end,lo_ms=lo,hi_ms=hi,early=False,input_dir=None)
            v.v32.write_json(out/'plan.json',plan);path=folder/'AUSDT_1m.csv.gz';b.to_csv(path,index=False);hash0=v.v32.hashfile(path)
            v.v32.write_json(folder/'AUSDT.json',dict(symbol='AUSDT',bars=len(b),full=True,reconciliation={'matched':len(ref),'mismatch':0},hashes={path.name:hash0}))
            events=pd.DataFrame({'symbol':['AUSDT','BUSDT']});b2=b.copy();b2.loc[0,'open']=100.04
            with patch.object(v,'parent',return_value=(manifest,events)),patch.object(v,'cohorts',return_value={'NEW_A':events}),patch.object(v,'checked',return_value=ref),patch.object(v,'load_minute',return_value=b2) as download:
                v.prepare(args);download.assert_called_once_with('BUSDT',lo,hi,None)
            m=json.loads((out/'summary.json').read_text());self.assertEqual(m['phase'],'COMPLETE');self.assertEqual(v.v32.hashfile(path),hash0);self.assertEqual(m['records'][1]['reconciliation']['accepted_open_only'],1);self.assertIn('legacy_reconciliation',m['records'][0]);self.assertTrue((out/'plan_v33_original.json').exists())

class QuarantineV333(unittest.TestCase):
    def test_arkm_high_low_remain_blocking(self):
        b=minute([(.1013,.1013,.1005,.1010)]*30+[(.1007,.1015,.1007,.1010)]*30)
        r=pd.DataFrame([[v.v1.STEP,.1012,.1012,.1005,.1010,300,30000],[2*v.v1.STEP,.1008,.1015,.1008,.1010,300,30000]],columns=v.v1.COLS)
        rec=v.reconcile_30m(b,r)
        self.assertEqual(rec['blocking_mismatch'],2)
        self.assertEqual([x['fields'] for x in rec['details']],[['open','high'],['open','low']])
    def test_v332_plan_migration(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'plan.json';old=dict(runner_sha256=v.V332_RUNNER_SHA256,reconciliation_policy=v.RECON_POLICY,parent='A',symbols=['S']);new=dict(old,runner_sha256='NEW')
            v.v32.write_json(p,old)
            with self.assertRaises(ValueError):v.upgrade_plan(p,new,False)
            with self.assertRaises(ValueError):v.upgrade_plan(p,dict(new,symbols=['X']),True)
            v.upgrade_plan(p,new,True);self.assertEqual(json.loads(p.with_name('plan_v332_original.json').read_text()),old)
    def test_quarantine_continues_and_resumes_without_portfolio(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'parent';root.mkdir();out=Path(d)/'out';start=v.v32.DAY;end=start+v.v1.STEP;lo=0;hi=end+2940*v.MIN
            b=minute([(100,101,99,100)]*(hi//v.MIN));ref=pd.DataFrame([[t,100,101,99,100,300,30000] for t in range(v.v1.STEP,hi+1,v.v1.STEP)],columns=v.v1.COLS)
            bad=b.copy();bad.loc[0,'high']=102
            manifest=dict(symbols=['AUSDT','BUSDT','CUSDT'],plan=dict(start_ms=start,end_ms=end));(root/'summary.json').write_text('{}')
            args=SimpleNamespace(run=str(root),out=str(out),max_new=0,early=False,rules=['NEW_A'],symbols=None,input_dir=None,upgrade_checkpoint=False)
            events=pd.DataFrame({'symbol':manifest['symbols']})
            with patch.object(v,'parent',return_value=(manifest,events)),patch.object(v,'cohorts',return_value={'NEW_A':events}),patch.object(v,'checked',return_value=ref),patch.object(v,'load_minute',side_effect=[b,bad,b]) as download:
                v.prepare(args);self.assertEqual(download.call_count,3)
                self.assertTrue((out/'minutes'/'CUSDT.json').exists());self.assertFalse((out/'minutes'/'BUSDT.json').exists());self.assertFalse((out/'summary.json').exists())
                c=json.loads((out/'coverage.json').read_text());self.assertEqual(c['phase'],'BLOCKED');self.assertEqual(len(c['records']),2);self.assertEqual(c['quarantined'][0]['symbol'],'BUSDT');self.assertEqual(c['pending'],[])
                v.prepare(args);self.assertEqual(download.call_count,3);self.assertFalse((out/'summary.json').exists())
                (out/'quarantine'/'BUSDT_1m.csv.gz').write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError,'Quarantine identity/hash mismatch'):v.prepare(args)

if __name__=='__main__':unittest.main()

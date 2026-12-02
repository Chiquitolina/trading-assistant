import copy
import csv
import json
import tempfile
import sqlite3
import math
import unittest
from pathlib import Path
from engine.live.data.rsi_market_exhaustion import detect_series, scan_bars, build_snapshot
from engine.live.data.rsi_market_registry import evidence_for, Registry, open_registry, get_event
from engine.live.data.rsi_market_geometry_v352 import classify, matches_profile, priority, geometry_of
from engine.live.data.rsi_market_geometry_audit_v352 import export
from engine.live.data.rsi_market_core import wilder

STEP=60000


def case(mode='strong',lower=False):
    n=120
    bars=[dict(timestamp=i*STEP,open=100.,high=100.5,low=99.5,close=100.,volume=1.,quote_volume=100.) for i in range(n)]
    rsi=[50.]*n
    def setbar(i,c,h=None):
        bars[i].update(open=c,close=c,high=c+.5 if h is None else h,low=c-.5)
    setbar(90,103,103.5);setbar(91,102);setbar(92,101);setbar(101,103)
    setbar(102,105,105.5);setbar(103,104.6);setbar(104,104.5)
    rsi[90]=92.;rsi[102]=84.
    if mode=='marginal':
        setbar(101,102);setbar(102,103.15,103.7);setbar(103,103.1,103.3);setbar(104,103.05,103.3)
    if mode=='sweep':
        setbar(101,102);setbar(102,102.8,103.7);setbar(103,102.7);setbar(104,102.5)
    if mode=='offset':
        setbar(102,103);setbar(103,104);setbar(104,105,105.5)
    if mode=='weak':
        for i in range(91,102):setbar(i,102.7,103.2)
        for i in range(91,102):rsi[i]=80.
    if mode=='intervening':setbar(96,106,106.5)
    if mode=='late':setbar(104,100)
    if lower:
        for b in bars:
            b['high'],b['low']=200-b['low'],200-b['high'];b['open']=200-b['open'];b['close']=200-b['close']
        rsi=[100-v for v in rsi]
    e=detect_series('TESTUSDT','1m',6,bars,rsi)[0]
    return e,evidence_for(e,bars,rsi),bars,rsi


class GeometryTests(unittest.TestCase):
    def test_two_impulses(self):
        e,b,_,_=case();g=classify(e,b);self.assertEqual(g['family'],'TWO_IMPULSES'); self.assertAlmostEqual(g['summary']['min_extension_tr'],2)
        self.assertEqual(g['summary']['confirm_delay_rsi_bars'],2)
        self.assertEqual(g['summary']['max_abs_offset_bars'],0)
    def test_marginal(self):
        e,b,_,_=case('marginal');g=classify(e,b);self.assertEqual(g['family'],'MARGINAL_RETEST');self.assertIn('MARGINAL_EXTENSION',g['flags'])
    def test_sweep(self):
        e,b,_,_=case('sweep');g=classify(e,b);self.assertEqual(g['family'],'SWEEP_RECLAIM');self.assertIn('WICK_ONLY_EXTENSION',g['flags'])
    def test_offset(self):
        e,b,_,_=case('offset');g=classify(e,b);self.assertEqual(g['family'],'ANCHOR_ISSUE');self.assertIn('OFFSET_GT_1',g['flags']);self.assertIn('PRICE_PIVOT_UNCONFIRMED',g['flags'])
    def test_weak(self):
        e,b,_,_=case('weak');g=classify(e,b);self.assertEqual(g['family'],'WEAK_SEPARATION');self.assertIn('WEAK_INTERMEDIATE_REBOUND',g['flags'])
    def test_intervening(self):
        e,b,_,_=case('intervening');g=classify(e,b);self.assertEqual(g['family'],'ANCHOR_ISSUE');self.assertIn('INTERVENING_PRICE_EXTREME',g['flags'])
    def test_symmetry(self):
        for mode in ('strong','marginal','sweep','weak','offset','late','intervening'):
            a,b,_,_=case(mode);c,d,_,_=case(mode,True);g,h=classify(a,b),classify(c,d)
            self.assertEqual(g['family'],h['family']);self.assertEqual(g['flags'],h['flags'])
            for k in ('min_extension_tr','min_close_rebound_tr','confirm_recovery_tr'):
                self.assertAlmostEqual(g['summary'][k],h['summary'][k])
    def test_no_future(self):
        e,b,bars,rsi=case();g=classify(e,b)
        post=[dict(x,rsi=99.) for x in bars if x['timestamp']+STEP>e['confirmed_ms']]
        for x in post:x['high']=9999
        self.assertEqual(g,classify(e,b+post))
        self.assertEqual(g,classify(e,b[:-1]+[b[-1]]+post))
        self.assertEqual(classify(e,b[:-1])['family'],'UNKNOWN')
    def test_missing_and_mismatch(self):
        e,b,_,_=case();self.assertEqual(classify(e,b[10:])['family'],'UNKNOWN')
        self.assertEqual(classify(e,b[:20]+b[21:])['family'],'UNKNOWN')
        x=copy.deepcopy(e);x['anchors'][0]['rsi']+=1;self.assertEqual(classify(x,b)['family'],'UNKNOWN')
    def test_recovery_and_profiles(self):
        e,b,_,_=case('late');e['geometry_v352']=classify(e,b)
        self.assertTrue(matches_profile(e,'STRUCTURAL'));self.assertFalse(matches_profile(e,'EARLY'))
        self.assertTrue(matches_profile(e,'ALL'));self.assertFalse(matches_profile(e,'SWEEP'))
        self.assertIn('LARGE_PRE_CONFIRM_RECOVERY',e['geometry_v352']['flags'])
        self.assertTrue(matches_profile({'event_id':'old'},'UNKNOWN'));self.assertFalse(matches_profile({'event_id':'old'},'STRUCTURAL'))
    def test_scan_identity_and_archive_audit(self):
        e,b,bars,rsi=case(); series={p:rsi for p in (6,9,14,21)}
        scan=scan_bars('TESTUSDT','1m',bars,True,series_by_period=series)
        got=next(x for x in scan['events'] if x['event_id']==e['event_id']);self.assertEqual({k:v for k,v in got.items() if k!='geometry_v352'},e)
        self.assertEqual(got['geometry_v352'],classify(e,b));json.dumps(scan,allow_nan=False)
        # Historical archive export recalculates from exact frozen PRE; no writes to source.
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'events.sqlite3';out=Path(d)/'audit.csv'
            reg=Registry(path,min_free=0)
            snap=build_snapshot('1m',120*STEP,'source',1,{'TESTUSDT':scan},120*STEP+1)
            reg.save(snap,{'TESTUSDT':scan},{'rows':[], 'metrics':{str(p):{'mean':50.} for p in (6,9,14,21)}})
            before=path.read_bytes();result=export(path,out,'1m',6,15,85)
            self.assertEqual(result['families'],{'TWO_IMPULSES':1});self.assertEqual(before,path.read_bytes())
            with out.open() as f: self.assertEqual(next(csv.DictReader(f))['event_id'],e['event_id'])
            with self.assertRaises(FileExistsError):export(path,out,'1m',6,15,85)
    def test_plateau_all_segments(self):
        e,b,bars,rsi=case();rsi[102]=91.;rsi[111]=90.
        bars[111].update(open=108.,close=108.,high=108.5,low=107.5)
        p=next(e for e in detect_series('TESTUSDT','1m',6,bars,rsi) if 'PLATEAU' in e['kind'])
        g=classify(p,evidence_for(p,bars,rsi));self.assertEqual(len(g['segments']),2);self.assertEqual(len(g['contacts']),3)
    def test_live_post_seed_exact_and_gap(self):
        from engine.live.data.rsi_market_post_rsi import live_rsi_from_archive,wilder_states,SEED_SCHEMA
        from engine.live.data.rsi_market_registry import pack
        prices=[100+math.sin(i*.21)*3+i*.02 for i in range(150)]
        rs=wilder(prices,6); states=wilder_states(prices,6)
        bars=[dict(timestamp=i*STEP,close=x) for i,x in enumerate(prices)]
        e=dict(event_id='x',tf='1m',period=6,confirmed_ms=120*STEP)
        pre=[dict(b,rsi=v) for b,v in zip(bars[90:120],rs[90:120])]
        g,l=states[119];seed=dict(gain=g,loss=l,close=prices[119])
        with sqlite3.connect(':memory:') as c:
            c.executescript(SEED_SCHEMA);c.execute('INSERT INTO post_rsi_seed VALUES (?,?,?)',('x','ORIGINAL_SEED',pack(seed)))
            origin,post=live_rsi_from_archive(c,e,pre,bars[120:]);self.assertEqual(origin,'ORIGINAL_SEED')
            for b,v in zip(post,rs[120:]):self.assertAlmostEqual(b['rsi'],v,places=10)
            self.assertEqual(len(live_rsi_from_archive(c,e,pre,bars[120:122]+bars[123:])[1]),2)
            altered=[dict(bars[120],close=prices[120]+10)]+bars[121:]
            self.assertNotEqual(live_rsi_from_archive(c,e,pre,altered)[1][0]['rsi'],post[0]['rsi'])
            c.execute('DELETE FROM post_rsi_seed');origin,post=live_rsi_from_archive(c,e,pre,bars[120:])
            self.assertEqual(origin,'RECONSTRUCTED_VERIFIED');self.assertAlmostEqual(post[0]['rsi'],rs[120],places=6)
    def test_snapshot_matches_archived_geometry(self):
        e,b,bars,rsi=case();g=classify(e,b)
        plain=scan_bars('TESTUSDT','1m',bars,False,series_by_period={p:rsi for p in (6,9,14,21)})
        self.assertEqual(next(x['geometry_v352'] for x in plain['events'] if x['event_id']==e['event_id']),g)

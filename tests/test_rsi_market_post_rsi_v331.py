import unittest
import random
import tempfile
from pathlib import Path
from copy import deepcopy
from engine.live.data.rsi_market_core import wilder, PERIODS, metrics
from engine.live.data.rsi_market_post_rsi import (wilder_states, rsi, infer_seed, continue_rsi, observations, PostRSI, read_followup)
from engine.live.data.rsi_market_registry import Registry, open_registry, get_event
from engine.live.data.rsi_market_exhaustion import scan_bars, build_snapshot
from engine.live.data.rsi_market_lifecycle import Lifecycle, read_post
from dashboard.views.rsi_market_quality_chart import figure
from test_rsi_market_quality_v33 import sample
from test_rsi_market_v1 import STEP


def real_bars(n=260):
    rand=random.Random(19); close=100.; out=[]
    for i in range(n):
        prev=close; close+=rand.uniform(-1.4,1.6)
        out.append(dict(timestamp=i*STEP,open=prev,close=close,high=max(prev,close)+.2,low=min(prev,close)-.2,volume=1.,quote_volume=100.))
    return out

def fake_post(e,values):
    return [dict(timestamp=e['confirmed_ms']+i*STEP,open=100.,close=100.,high=101.,low=99.,volume=1.,quote_volume=100.,rsi=float(v)) for i,v in enumerate(values)]

class PostRSITests(unittest.TestCase):
    def test_all_periods_original_and_inferred(self):
        bars=real_bars(); prices=[b['close'] for b in bars]
        for p in PERIODS:
            rs=wilder(prices,p); states=wilder_states(prices,p)
            self.assertEqual(rs,[rsi(*s) if s else None for s in states])
            pre=[dict(b,rsi=v) for b,v in zip(bars[130:170],rs[130:170])]; e=dict(tf='1m',period=p,confirmed_ms=170*STEP)
            g,l=states[169]; exact=dict(gain=g,loss=l,close=prices[169]); inferred=infer_seed(pre,p); self.assertIsNotNone(inferred)
            for seed in (exact,inferred):
                result=continue_rsi(e,pre,bars[170:],seed)
                self.assertEqual(len(result),90)
                for b,v in zip(result,rs[170:]): self.assertAlmostEqual(b['rsi'],v,places=7)
    def test_unknown_and_inconsistent(self):
        self.assertIsNone(infer_seed([dict(close=100+i,rsi=100.) for i in range(30)],6))
        bars=real_bars(); rs=wilder([x['close'] for x in bars],6)
        pre=[dict(b,rsi=r) for b,r in zip(bars[100:130],rs[100:130])]; pre[10]['rsi']+=1
        self.assertIsNone(infer_seed(pre,6))
    def test_gap_and_cap(self):
        bars=real_bars(400); rs=wilder([x['close'] for x in bars],6); g,l=wilder_states([x['close'] for x in bars],6)[169]
        pre=[dict(b,rsi=v) for b,v in zip(bars[140:170],rs[140:170])]; e=dict(tf='1m',period=6,confirmed_ms=170*STEP); seed=dict(gain=g,loss=l,close=pre[-1]['close'])
        self.assertEqual(len(continue_rsi(e,pre,bars[170:],seed)),120)
        self.assertEqual(len(continue_rsi(e,pre,bars[170:173]+bars[174:],seed)),3)
    def test_cross_reentry_invalidation_separate(self):
        e,pre,_=sample(); path=fake_post(e,[60,81,88,93,50]); path[-1]['close']=120
        x=observations(e,pre,path); t=e['confirmed_ms']; self.assertEqual(x['trendline_break_ms'],t+2*STEP); self.assertEqual(x['reentry_ms'],t+3*STEP); self.assertEqual(x['rsi_invalidation_ms'],t+4*STEP); self.assertEqual(x['adverse_price_close_break_ms'],t+5*STEP)
        self.assertIsNone(observations(e,pre,path[:2])['rsi_invalidation_ms'])
    def test_bullish_symmetry(self):
        e,pre,_=sample(False); path=fake_post(e,[40,19,12,7,50]); path[-1]['close']=80
        x=observations(e,pre,path); t=e['confirmed_ms']; self.assertEqual(x['trendline_break_ms'],t+2*STEP); self.assertEqual(x['reentry_ms'],t+3*STEP); self.assertEqual(x['rsi_invalidation_ms'],t+4*STEP); self.assertEqual(x['adverse_price_close_break_ms'],t+5*STEP)
    def test_second_divergence_needs_two_right_closes(self):
        e,pre,_=sample(); path=fake_post(e,[50,60,70,74,60,50,45]); path[3]['high']=120
        self.assertFalse(observations(e,pre,path[:5])['second_divergences'])
        result=observations(e,pre,path[:6]); self.assertEqual(len(result['second_divergences']),1); self.assertEqual(result['second_divergences'][0]['confirmed_ms'],e['confirmed_ms']+6*STEP)
    def test_three_contact_zone(self):
        e,pre,_=sample(); path=fake_post(e,[40,50,70,50,40,45,51,71,51,40,45,52,69,52,40]); x=observations(e,pre,path)
        self.assertEqual(len(x['levels']),1); self.assertEqual(x['levels'][0]['side'],'RESISTANCE'); self.assertFalse(observations(e,pre,path[:-1])['levels'])
    def test_chart_continuity_and_hidden(self):
        e,pre,_=sample(); path=fake_post(e,[60,81,88,93,50]); a,qa=figure(e,pre,15,85,post=path,post_count=0); b,qb=figure(e,pre,15,85,post=path,post_count=3,post_swings=True)
        self.assertEqual(qa,qb); self.assertFalse(any(t.name=='RSI 6 POST' for t in a.data)); tr=next(t for t in b.data if t.name=='RSI 6 POST'); self.assertEqual(list(tr.y),[pre[-1]['rsi'],60,81,88]); self.assertFalse(any(t.name=='Invalidación RSI' for t in b.data))
        self.assertFalse(any(t.name=='RSI 6 POST' for t in figure(e,pre,15,85,post=path,post_count=5,post_rsi=False)[0].data))
    def test_registry_seed_and_followup_restart(self):
        bars=real_bars(400); scan=None
        for end in range(180,260):
            scan=scan_bars('BTCUSDT','1m',bars[:end],with_evidence=True)
            if scan['events']: break
        self.assertTrue(scan['events']); e=scan['events'][0]; eid=e['event_id']; target=end*STEP
        snap=build_snapshot('1m',target,'s',1,{'BTCUSDT':scan},target+8000); market=dict(rows=[],metrics={str(p):metrics([],p) for p in PERIODS})
        with tempfile.TemporaryDirectory() as d:
            reg=Registry(Path(d)/'events.sqlite3',min_free=0); reg.save(snap,{'BTCUSDT':scan},market)
            with open_registry(reg.path) as c: before=get_event(c,eid); self.assertEqual(c.execute('SELECT origin FROM post_rsi_seed WHERE event_id=?',(eid,)).fetchone()[0],'ORIGINAL_SEED')
            target+=10*STEP; Lifecycle(reg).advance('1m',target,{'BTCUSDT':bars[:end+10]}); post=PostRSI(reg); self.assertGreater(post.advance('1m',target)['processed'],0)
            self.assertEqual(PostRSI(reg).advance('1m',target)['processed'],0)
            with open_registry(reg.path) as c:
                self.assertEqual(get_event(c,eid),before); _,path,_=read_post(c,eid); origin,series=read_followup(c,eid,path); self.assertEqual(origin,'ORIGINAL_SEED'); self.assertEqual(len(series),len(path)); rs=wilder([x['close'] for x in bars],e['period']); self.assertAlmostEqual(series[-1]['rsi'],rs[series[-1]['timestamp']//STEP])
    def test_old_event_backfill_and_batch(self):
        bars=real_bars(400)
        for end in range(180,260):
            scan=scan_bars('BTCUSDT','1m',bars[:end],with_evidence=True)
            if scan['events']: break
        scan.pop('seeds'); target=end*STEP; snap=build_snapshot('1m',target,'s',1,{'BTCUSDT':scan},target+8000); market=dict(rows=[],metrics={str(p):metrics([],p) for p in PERIODS})
        with tempfile.TemporaryDirectory() as d:
            reg=Registry(Path(d)/'events.sqlite3',min_free=0); reg.save(snap,{'BTCUSDT':scan},market); Lifecycle(reg).advance('1m',target,{'BTCUSDT':bars[:end]})
            worker=PostRSI(reg,batch=1); self.assertEqual(worker.advance('1m',target)['processed'],1)
            while worker.advance('1m',target)['pending']: pass
            with open_registry(reg.path) as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM post_rsi_followup WHERE origin='RECONSTRUCTED_VERIFIED'").fetchone()[0],len(scan['events']))
            reg.min_free=10**18
            with self.assertRaises(OSError): worker.advance('1m',target)

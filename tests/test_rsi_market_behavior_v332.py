import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from engine.live.data.rsi_market_behavior import classify,cohort,coverage,matches,compare
from engine.live.data.rsi_market_registry import Registry,open_registry,pack,get_event
from engine.live.data.rsi_market_lifecycle import Lifecycle
from engine.live.data.rsi_market_post_rsi import PostRSI,status_key
from engine.live.data.rsi_market_exhaustion import scan_bars,build_snapshot
from engine.live.data.rsi_market_service import Worker
from engine.live.data.rsi_market_core import PERIODS,metrics
from engine.live.data.redis_market_data_protocol import STATUS_KEY,HEARTBEAT_KEY,REPLAY_CLOCK_KEY,history_key
from test_rsi_market_v1 import FakeRedis,bar,STEP
from test_rsi_market_post_rsi_v331 import real_bars


class BehaviorTests(unittest.TestCase):
    def setUp(self):
        self.e=dict(tf='1m',kind='BEARISH_DIVERGENCE',confirmed_ms=100*STEP)
        t=self.e['confirmed_ms']; self.p=dict(values=[50]*10,observations=dict(bars=10,trendline_break_ms=t+3*STEP,reentry_ms=t+8*STEP,second_divergences=[dict(confirmed_ms=t+5*STEP)],levels=[dict(side='RESISTANCE',confirmed_ms=t+7*STEP)]))
    def test_fixed_horizon_and_censoring(self):
        a=classify(self.e,self.p,'ORIGINAL_SEED',5)
        self.assertEqual((a['trendline'],a['second'],a['extreme'],a['resistance'],a['plateau']),('YES','YES','NO','NO','NA'))
        self.assertIsNone(a['extreme_ms']); self.assertTrue(a['horizon_rsi_complete'])
        b=classify(self.e,self.p,'ORIGINAL_SEED',15)
        self.assertEqual((b['trendline'],b['invalid']),('YES','UNKNOWN')); self.assertFalse(b['horizon_rsi_complete'])
        self.assertEqual(classify(self.e,self.p,'UNAVAILABLE',5)['trendline'],'UNKNOWN')
    def test_sequence_ties_and_filters(self):
        a=classify(self.e,self.p,'ORIGINAL_SEED',10)
        self.assertTrue(matches(a,['trendline','second','extreme'],'SEQUENCE'))
        self.assertFalse(matches(a,['second','trendline'],'SEQUENCE'))
        self.assertTrue(matches(a,['invalid','extreme'],'ANY'))
        self.assertFalse(matches(a,['invalid','extreme'],'ALL'))
        a['second_ms']=a['trendline_ms']; self.assertFalse(matches(a,['trendline','second'],'SEQUENCE'))
        self.assertTrue(matches(a,['invalid'],'ALL','NO'))
    def test_compare_maturity_and_separate_discovery(self):
        base=dict(tf='1m',period=6,kind='BEARISH_DIVERGENCE',discovery='ON_CONFIRMATION_CLOSE',directional_return=1.,mfe=2.,mae=.5)
        a=dict(base,**classify(self.e,self.p,'ORIGINAL_SEED',5)); b=dict(base,**classify(self.e,self.p,'ORIGINAL_SEED',15)); c=dict(a,discovery='LATE_OBSERVATION')
        result=compare([a,b,c],['trendline']); self.assertEqual(sum(r['events'] for r in result),3); self.assertEqual(sum(r['evaluated'] for r in result),2)
        self.assertEqual(next(r for r in result if r['status']=='UNKNOWN')['avg_return'],None)
        combo=[r for r in compare([a,b],['trendline','second'],mode='SEQUENCE') if r['behavior'].startswith('COMBO')]
        self.assertEqual({r['status']:r['evaluated'] for r in combo},{'YES':1,'UNKNOWN':0})
    def test_scheduler_round_robin_same_close_and_replay(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m','5m'],service_id='source',symbols=1)); c.data[HEARTBEAT_KEY]='1'
        life=Mock(); life.advance.return_value={}; post=Mock(); post.advance.return_value=dict(processed=1,pending=4,origins={})
        now=200*STEP+8000
        for tf in ('1m','5m'):
            c.history[history_key('BTCUSDT',tf)]=[bar(i,tf=tf) for i in range(200 if tf=='1m' else 40)]
        w=Worker(c,['BTCUSDT'],lifecycle=life,post_rsi=post); w.tick(now)
        initial=c.reads; life_count=life.advance.call_count; self.assertEqual(life_count,2)
        w.tick(now+15000); w.tick(now+30000)
        self.assertEqual(c.reads,initial); self.assertEqual(life.advance.call_count,life_count)
        calls=[x for x in post.advance.call_args_list if x.kwargs]
        self.assertEqual(len(calls),3); self.assertEqual({x.args[0] for x in calls},{'1m','5m'}); self.assertTrue(all(x.kwargs['limit']==100 for x in calls))
        self.assertEqual(json.loads(c.data[status_key('1m')])['phase'],'OK')
        count=post.advance.call_count; c.data[REPLAY_CLOCK_KEY]='replay'; w.tick(now+45000); self.assertEqual(post.advance.call_count,count)
    def test_scheduler_error_and_no_lifecycle_success(self):
        c=FakeRedis(); w=Worker(c,[],lifecycle=Mock(),post_rsi=Mock()); w.post_rsi.advance.side_effect=OSError('guard'); w.post_ready={'1m':123}; w.post_pending={'1m':4}
        w.drain_backlog(['1m','5m'],1000); self.assertEqual(json.loads(c.data[status_key('1m')])['phase'],'ERROR'); self.assertNotIn(status_key('5m'),c.data)
        w.drain_backlog(['1m','5m'],1001); self.assertEqual(w.post_rsi.advance.call_count,1)
    def test_real_cohort_and_priority(self):
        bars=real_bars(400)
        for end in range(180,260):
            scan=scan_bars('BTCUSDT','1m',bars[:end],with_evidence=True)
            if len(scan['events'])>=2: break
        self.assertGreaterEqual(len(scan['events']),2); target=end*STEP
        snap=build_snapshot('1m',target,'s',1,{'BTCUSDT':scan},target+8000); market=dict(rows=[],metrics={str(p):metrics([],p) for p in PERIODS})
        with tempfile.TemporaryDirectory() as d:
            reg=Registry(Path(d)/'events.sqlite3',min_free=0); reg.save(snap,{'BTCUSDT':scan},market)
            life=Lifecycle(reg); life.advance('1m',target,{'BTCUSDT':bars[:end]})
            post=PostRSI(reg); a=post.advance('1m',target,limit=1,budget_s=1); self.assertEqual(a['processed'],1)
            with open_registry(reg.path) as c:
                first=c.execute('SELECT event_id FROM post_rsi_followup').fetchone()[0]; before=get_event(c,first); cov=coverage(c)[0]; self.assertEqual(cov['followups'],1); self.assertEqual(cov['queued'],len(scan['events'])-1)
            life.advance('1m',target+STEP,{'BTCUSDT':bars[:end+1]}); post.advance('1m',target+STEP,limit=1)
            with open_registry(reg.path) as c:
                self.assertEqual(coverage(c)[0]['followups'],2); self.assertEqual(get_event(c,first),before)
                rows=cohort(c,0,target+9000,5,tf='1m',extreme=False); self.assertEqual(len(rows),len(scan['events'])); self.assertEqual(sum(r['origin']=='PENDING' for r in rows),len(rows)-2)
                self.assertEqual(cohort(c,0,target+9000,5,kinds=[],extreme=False),[])
            while post.advance('1m',target+STEP,limit=1)['pending']: pass
            with open_registry(reg.path) as c: self.assertEqual(coverage(c)[0]['queued'],0)

if __name__=='__main__': unittest.main()

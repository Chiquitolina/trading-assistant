import json
import math
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from engine.live.data.rsi_market_structures import *
from engine.live.data.rsi_market_core import wilder
from engine.live.data.rsi_market_service import Worker
from engine.live.data.redis_market_data_protocol import history_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY
from test_rsi_market_v1 import FakeRedis,bar,STEP
from dashboard.views.rsi_market_structures_chart import chart


def candles(n=60):
    return [dict(timestamp=i*STEP,open=100.,high=101.,low=99.,close=100.,volume=1.) for i in range(n)]


def series_with(points,n=60):
    # Piecewise linear path, final pivot confirms at last bar.
    points=sorted(points); out=[]
    for i in range(n):
        if i<=points[0][0]: v=points[0][1]
        elif i>=points[-1][0]: v=points[-1][1]
        else:
            a,b=next((a,b) for a,b in zip(points,points[1:]) if a[0]<=i<=b[0]); v=a[1]+(b[1]-a[1])*(i-a[0])/(b[0]-a[0])
        out.append(v)
    return out


def horizontal():
    b=candles(); v=series_with([(0,35),(15,80),(25,40),(35,81),(45,40),(57,80),(59,65)])
    return b,v, next(e for e in detect('BTCUSDT','1m',6,b,v) if e['family']=='HORIZONTAL')

class StructureTests(unittest.TestCase):
    def test_horizontal_independent_of_flat_price(self):
        b,v,e=horizontal(); self.assertEqual(e['kind'],'RESISTANCE'); self.assertEqual(len(e['anchors']),3)
        self.assertEqual(e['confirmed_ms'],60*STEP); self.assertEqual(e['price_context']['UPPER']['label'],'UNKNOWN')
        self.assertEqual(e['bounds'][0]['slope'],0)
        self.assertFalse(any(x['family']=='HORIZONTAL' for x in detect('BTCUSDT','1m',6,b[:-1],v[:-1])))
        self.assertEqual(detect('BTCUSDT','1m',6,b,v),detect('BTCUSDT','1m',6,b,v))
    def test_support_symmetry(self):
        b,v,_=horizontal(); e=next(e for e in detect('BTCUSDT','1m',6,b,[100-x for x in v]) if e['family']=='HORIZONTAL'); self.assertEqual(e['kind'],'SUPPORT')
    def test_trend_and_compression_and_reconstruction(self):
        b=candles()
        v=series_with([(0,35),(15,91),(25,20),(35,81),(45,20),(57,70),(59,50)])
        self.assertIn('UPPER_DESC',[e['kind'] for e in detect('BTCUSDT','1m',6,b,v)])
        v=series_with([(0,35),(15,90),(25,18),(35,82),(45,34),(57,70),(59,55)])
        self.assertIn('CONVERGING',[e['kind'] for e in detect('BTCUSDT','1m',6,b,v)])
        v=series_with([(0,35),(15,65),(25,30),(35,73),(45,40),(57,86),(59,65)])
        self.assertIn('RECONSTRUCTION_UP',[e['kind'] for e in detect('BTCUSDT','1m',6,b,v)])
    def test_range(self):
        b=candles(); v=series_with([(0,50),(8,20),(16,80),(24,21),(32,81),(40,20),(57,80),(59,65)])
        self.assertIn('RANGE',[e['kind'] for e in detect('BTCUSDT','1m',6,b,v)])
    def test_real_wilder_detect_and_persist(self):
        rng=random.Random(42); step=STEP; samples={}
        for i in range(40):
            p=100.; rows=[]
            for j in range(250):
                q=p*(1+rng.gauss(0,.003)); rows.append(dict(timestamp=j*step,open=p,close=q,high=max(p,q)*1.001,low=min(p,q)*.999,volume=1.)); p=q
            samples[str(i)]=rows
        with tempfile.TemporaryDirectory() as d:
            r=StructuralRegistry(Path(d)/'s.sqlite',min_free=0); result=r.advance('1m',250*step,samples,'source',250*step+1)
            self.assertGreater(result['inserted'],0); self.assertEqual(result['eligible']['21'],40)
            with open_structures(r.path) as c:
                sid=c.execute('SELECT id FROM structures LIMIT 1').fetchone()[0]; e,post,events=detail(c,sid)
                self.assertEqual(e['pre'][-1]['timestamp']+step,e['confirmed_ms']); self.assertEqual(e['source_id'],'source'); self.assertFalse(post); self.assertFalse(events)
                self.assertAlmostEqual(e['pre'][-1]['rsi'],wilder([b['close'] for b in samples[e['symbol']]],e['period'])[-1])
    def test_noise_and_gap(self):
        b,v,_=horizontal(); v=series_with([(0,76),(15,80),(25,77),(35,81),(45,78),(57,80),(59,79)])
        self.assertFalse(detect('BTCUSDT','1m',6,b,v)); b[25]['timestamp']+=STEP
        with self.assertRaises(ValueError): detect('BTCUSDT','1m',6,b,v)
    def test_lifecycle_defense_break_retest_reclaim(self):
        _,_,e=horizontal(); s=initial_state(e); center=e['bounds'][0]['value']; t=e['confirmed_ms']; kinds=[]
        for i,x in enumerate([center,center-5,center+5,center+5,center,center+5,center-5,center-5],1):
            _,ev=advance_structure(e,s,t+i*STEP,x); kinds.extend(r['kind'] for r in ev)
        self.assertEqual(kinds,['CONTACT','DEFENSE','BREAK_UP','RETEST','RETEST_HELD','RECLAIM']); self.assertFalse(s['sides']['UPPER']['broken'])
        self.assertEqual(advance_structure(e,s,t+8*STEP,99),(None,[])); self.assertEqual(advance_structure(e,s,t+10*STEP,99)[0],'GAP')
    def test_expiry(self):
        _,_,e=horizontal(); s=initial_state(e); t=e['confirmed_ms']
        for i in range(1,121): status,ev=advance_structure(e,s,t+i*STEP,50)
        self.assertEqual(status,'COMPLETED'); self.assertEqual(ev[-1]['kind'],'COMPLETED')
    def test_persist_and_restart_continuous_wilder(self):
        b=[dict(x,close=100+math.sin(i/5),open=100+math.sin(i/5)) for i,x in enumerate(candles(205))]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'s.sqlite'; reg=StructuralRegistry(path,min_free=0)
            # Ensure a valid persisted structure independent of test-price path.
            _,_,e=horizontal(); target=200*STEP; e['confirmed_ms']=target; shift=140*STEP
            for p in e['anchors']: p['close_ms']+=shift; p['confirmed_ms']+=shift
            for p in e['bounds']: p['origin_ms']+=shift
            for p in e['pre']: p['timestamp']+=shift
            with patch('engine.live.data.rsi_market_structures.detect',side_effect=lambda s,t,p,b,v:[e] if p==6 else []):
                self.assertEqual(reg.advance('1m',target,{'BTCUSDT':b[:200]},'x',target+1)['inserted'],1)
            reg=StructuralRegistry(path,min_free=0)
            for i in range(201,206): reg.advance('1m',i*STEP,{'BTCUSDT':b[i-100:i]},'x',i*STEP+1)
            self.assertEqual(reg.advance('1m',205*STEP,{'BTCUSDT':b[-100:]},'x',205*STEP+1)['scanned'],0)
            with open_structures(path) as c:
                got,post,ev=detail(c,e['structure_id']); self.assertEqual(got['anchors'],e['anchors']); self.assertEqual(len(post),5)
                self.assertAlmostEqual(post[-1]['rsi'],wilder([x['close'] for x in b],6)[-1],places=10)
                self.assertEqual(c.execute('SELECT COUNT(*) FROM samples').fetchone()[0],5)
                self.assertEqual(c.execute('SELECT COUNT(*) FROM structures WHERE id=?',(e['structure_id'],)).fetchone()[0],1)
            reg.advance('1m',207*STEP,{'BTCUSDT':[dict(b[-1],timestamp=206*STEP)]},'x',207*STEP+1)
            with open_structures(path) as c: self.assertEqual(detail(c,e['structure_id'])[0]['state'],'GAP')
    def test_read_only_guard(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'x.sqlite'; reg=StructuralRegistry(path,min_free=10**18)
            with self.assertRaises(OSError): reg.advance('1m',STEP,{},'s',STEP)
            with self.assertRaises(sqlite3.Error):
                with open_structures(path): pass
            self.assertFalse(path.exists())
    def test_integration_no_new_reads_replay(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='s',symbols=1)); c.data[HEARTBEAT_KEY]='1'; c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(200)]
        reg=Mock(); reg.advance.return_value=dict(inserted=0); w=Worker(c,['BTCUSDT'],structures=reg); w.tick(200*STEP+8000)
        self.assertEqual(c.reads,1); self.assertEqual(reg.advance.call_count,1); self.assertEqual(json.loads(c.data[status_key('1m')])['phase'],'OK')
        w.tick(200*STEP+9000); self.assertEqual(reg.advance.call_count,1)
        c.data[REPLAY_CLOCK_KEY]='1'; w.tick(201*STEP+8000); self.assertEqual(reg.advance.call_count,1)
    def test_chart_pre_isolation(self):
        b,v,e=horizontal(); post=[dict(b[-1],timestamp=60*STEP,rsi=92)]; transitions=[dict(kind='BREAK_UP',side='UPPER',close_ms=61*STEP,value=92)]
        pre=chart(e,post,transitions,False); empty=chart(e,[],[],False); full=chart(e,post,transitions,True)
        self.assertEqual(pre.to_json(),empty.to_json()); self.assertEqual(full.data[1].y[-1],92); self.assertEqual(len(full.data[1].y),61)

if __name__=='__main__': unittest.main()

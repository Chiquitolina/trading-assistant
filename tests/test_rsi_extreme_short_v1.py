import unittest,json
from engine.live.data.rsi_extreme_short_v1 import Bar,Detector,Rules,Policy,simulate,STEP
from engine.live.data.rsi_extreme_short_shadow_v1 import candidate,gate

def bar(i,rsi,c=100,h=None,l=None,o=None):
    o=c if o is None else o
    return Bar(i*STEP,o,max(c,o)+.01 if h is None else h,min(c,o)-.01 if l is None else l,c,rsi)

def setup():
    d=Detector()
    for i in range(1,7): d.step(bar(i,90,99))
    return d

class DetectorTests(unittest.TestCase):
    def test_double_top(self):
        d=setup(); self.assertEqual(d.step(bar(7,97.5,100))[0]['kind'],'EXTREME'); self.assertEqual(d.step(bar(8,96.8,100.1)),[])
        e=d.step(bar(9,97.3,101))[0]; self.assertEqual(e['family'],'DOUBLE_TOP'); self.assertEqual(e['kind'],'FORMATION'); self.assertEqual(d.step(bar(10,94,100,o=101))[0]['kind'],'REJECTION'); self.assertEqual(d.step(bar(11,93,99)),[])
    def test_plateau(self):
        d=setup(); d.step(bar(7,97.5,100)); d.step(bar(8,97.5,100.1)); self.assertEqual(d.step(bar(9,97.5,101))[0]['family'],'PLATEAU_EXTENSION')
    def test_falling_rsi_not_plateau(self):
        d=setup(); d.step(bar(7,97.5,100)); d.step(bar(8,96.8,100.1)); self.assertEqual(d.step(bar(9,95.1,101)),[])
    def test_no_price_extension(self):
        d=setup(); d.step(bar(7,97.5,100)); d.step(bar(8,96.8,100)); self.assertEqual(d.step(bar(9,97.3,100)),[])
    def test_new_rsi_high(self):
        d=setup(); d.step(bar(7,97.5,100)); d.step(bar(8,96.8,100)); self.assertEqual(d.step(bar(9,99,101)),[])
    def test_gap(self):
        d=setup(); d.step(bar(7,97.5)); self.assertEqual(d.step(bar(10,97.3,101)),[]); self.assertIsNone(d.ep)
    def test_initial_extreme_unknown(self):
        d=Detector(); self.assertEqual(d.step(bar(1,99)),[]); self.assertEqual(d.step(bar(2,99)),[])
    def test_expiry(self):
        d=setup(); d.step(bar(7,97));
        for i in range(8,29): d.step(bar(i,97))
        self.assertIsNone(d.ep)
    def test_invalid_bar(self):
        d=setup(); d.step(bar(7,97)); d.step(bar(8,float('nan'))); self.assertIsNone(d.ep)
    def test_causal_prefix(self):
        seq=[bar(i,90,99) for i in range(1,7)]+[bar(7,97.5,100),bar(8,96.8,100.1),bar(9,97.3,101)]
        def run(xs):
            d=Detector(); return [e for b in xs for e in d.step(b)]
        self.assertEqual(run(seq),[e for e in run(seq+[bar(10,100,105)]) if e['close_ms']<=9*STEP])

class FillTests(unittest.TestCase):
    def test_delay_and_touch(self):
        p=Policy('x','EXTREME',1,ttl=1,horizon=2)
        grid=[[100,100,100,100],[100,104,99,100],[100,101,99,100]]
        self.assertEqual(simulate(grid,0,p,3)['status'],'EXPIRED')
    def test_fill_bar_no_tp(self):
        p=Policy('x','FORMATION',1,ttl=1,horizon=2,delay=0)
        grid=[[100,100,100,100],[100,101.1,98,101],[101,101.1,100.9,101]]
        self.assertEqual(simulate(grid,0,p,3)['status'],'TIME')
    def test_fill_bar_stop(self):
        p=Policy('x','FORMATION',1,ttl=1,horizon=2,delay=0)
        grid=[[100,100,100,100],[100,103,98,101]]
        self.assertEqual(simulate(grid,0,p,2)['status'],'SL_FILL_BAR')
    def test_both_stop(self):
        p=Policy('x','FORMATION',1,ttl=1,horizon=2,delay=0)
        grid=[[100,100,100,100],[100,101.1,100,101],[101,103,98,101]]
        self.assertEqual(simulate(grid,0,p,3)['status'],'SL')
    def test_censor(self):
        p=Policy('x','FORMATION',1,ttl=1,horizon=2,delay=0)
        self.assertEqual(simulate([[100,100,100,100],[100,101.1,100,101]],0,p,2)['status'],'CENSORED_FILLED')

class ShadowTests(unittest.TestCase):
    def test_gate(self):
        h=dict(run_id='r',source_id='s',early_epoch='e',phase='RUNNING',symbol_early=True,updated_ms=1000); s=dict(service_id='s',phase='READY',running=True)
        vals=[json.dumps(h),json.dumps(s),'1',None]; self.assertEqual(gate(vals,1000),('r','s','e')); self.assertIsNone(gate(vals[:3]+['replay'],1000)); self.assertIsNone(gate(vals,20000))
    def test_snapshot(self):
        x=dict(run_id='r',source_id='s',early_epoch='e',tf='1m',symbol='BTCUSDT',close_ms=STEP,updated_ms=STEP+1,bootstrap=False,readiness_mode='MARKER',row=dict(symbol='BTCUSDT',price=100,bars=400,rsi_6=97))
        m=dict(symbol='BTCUSDT',timeframe='1m',type='closed_candle',timestamp=0,open=99,high=101,low=98,close=100,volume=1)
        self.assertIsNotNone(candidate(json.dumps(x),json.dumps(m),'BTCUSDT',('r','s','e'),STEP,STEP+2)); self.assertIsNone(candidate(json.dumps(x),json.dumps(m),'BTCUSDT',('r','other','e'),STEP,STEP+2)); self.assertIsNone(candidate(json.dumps(x),json.dumps(m),'BTCUSDT',('r','s','e'),STEP,STEP+30000)); x['bootstrap']=True; self.assertIsNone(candidate(json.dumps(x),json.dumps(m),'BTCUSDT',('r','s','e'),STEP,STEP+2))
class AuditTests(unittest.TestCase):
    def test_v351_fixture(self):
        import tempfile
        from pathlib import Path
        import numpy as np
        from engine.live.data.rsi_market_history_v351 import make_plan,save_symbol,atomic_json
        from engine.live.data.rsi_extreme_short_audit_v1 import run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); plan=make_plan('2020-01-01','2020-01-02',['BTCUSDT']); atomic_json(root/'plan.json',plan)
            grid=np.tile(np.array([99.,99.01,98.99,99.,1.,99.,90.]),(2880,1)); grid[1440:1443,:4]=[[99,100.01,98.99,100],[100,100.11,99.99,100.1],[100.1,101.01,100.09,101]]; grid[1440:1443,6]=[97.5,96.8,97.3]; grid[1443,:4]=[101,101.01,99.9,100]; grid[1443,6]=94
            save_symbol(root,plan,'BTCUSDT',grid,[],[])
            result=run(root,root/'out'); self.assertEqual(result['signals'],{'EXTREME':1,'FORMATION':1,'REJECTION':1}); self.assertEqual(result['results']['B_FORMATION_LIMIT']['opportunities'],1); self.assertTrue((root/'out'/'signals.csv').is_file())
if __name__=='__main__': unittest.main()

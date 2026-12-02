import tempfile,unittest,json,sqlite3
from pathlib import Path
from unittest.mock import patch
from engine.live.data.rsi_pump_p02_registry_v2 import *
from engine.live.data.rsi_market_core import wilder_bundle
from engine.live.data.rsi_market_service import Worker
from test_rsi_market_adaptive_v342 import put,tick,TARGET,SYMS
from test_rsi_market_performance_v341 import ready,get

def bar(i,p):return dict(timestamp=i*STEP,open=p,high=p+.1,low=p-.1,close=p,volume=1.,quote_volume=p)

def fixture():
    bars=[bar(i,100.+(i%2)*.05) for i in range(400)]
    bars[-1]=bar(399,110.)
    t=400*STEP;r=wilder_bundle([x['close'] for x in bars],periods=(6,))[0][6][-1]
    e=dict(event_id='X',symbol='X',tf=1,stage='FORMATION',h1_ms=t-4*STEP,h2_ms=t,close_ms=t,published_ms=t+500,pump_pct=12.,h1_rsi=99.,h2_rsi=r,delta_rsi=6.,extension_pct=1.,gap_bars=4,h2_price=110.1,h2_low=109.9,evidence=[dict(bars[-1],timestamp=t,rsi=r)])
    return bars,e

def capture(t,e=None,bootstrap=False,run='a'):
    return dict(close_ms=t,run_id=run,source_id='s',early_epoch='e',bootstrap=bootstrap,published_events=[e] if e else [],expected=1,eligible=1,counts={'OK':1})

class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'db.sqlite';self.reg=P02Registry(self.path,min_free=0);self.b,self.e=fixture();self.t=self.e['close_ms']
    def test_read_does_not_create(self):
        self.assertEqual(read_events(self.path),[]);self.assertFalse(self.path.exists())
    def test_insert_dedup_restart(self):
        c=capture(self.t,self.e);self.assertEqual(self.reg.advance(c,{'X':self.b})['inserted'],1);self.assertEqual(P02Registry(self.path,min_free=0).advance(capture(self.t,self.e,run='b'),{'X':self.b})['duplicates'],1);self.assertEqual(len(read_events(self.path)),1)
        self.assertIn('wilder_seed',read_events(self.path)[0])
    def test_bootstrap_late_excluded(self):
        self.assertEqual(self.reg.advance(capture(self.t,self.e,True),{'X':self.b})['excluded'],1);self.assertEqual(self.reg.advance(capture(self.t,dict(self.e,published_ms=self.t+STEP)),{'X':self.b})['excluded'],1);self.assertFalse(read_events(self.path))
    def test_complete_continuous(self):
        self.reg.advance(capture(self.t,self.e),{'X':self.b});future=[bar(i,109.-(i-400)*.01) for i in range(400,520)];target=520*STEP
        out=self.reg.advance(capture(target),{'X':self.b+future});self.assertEqual(out['appended'],120);self.assertEqual(read_events(self.path)[0]['post_state'],'COMPLETED');p=read_post('X',self.path);expected=wilder_bundle([x['close'] for x in self.b+future],periods=(6,))[0][6][400:];self.assertEqual([x['rsi'] for x in p],expected);self.assertEqual(p[0]['origin'],'RECOVERED_HISTORY');self.assertEqual(p[-1]['origin'],'CAPTURED_CLOSE');self.assertEqual(self.reg.advance(capture(target+STEP),{})['appended'],0)
    def test_gap_recovery(self):
        self.reg.advance(capture(self.t,self.e),{'X':self.b});x=bar(400,109.);y=bar(401,108.)
        self.reg.advance(capture(self.t+2*STEP),{'X':[y]});self.assertEqual(read_events(self.path)[0]['post_reason'],'WAITING_FOR_GAP');self.assertFalse(read_post('X',self.path));self.reg.advance(capture(self.t+3*STEP),{'X':[x,y,bar(402,107.)]});self.assertEqual(len(read_post('X',self.path)),3)
    def test_gap_permanent(self):
        self.reg.advance(capture(self.t,self.e),{'X':self.b});self.reg.advance(capture(self.t+520*STEP),{});self.assertEqual(read_events(self.path)[0]['post_state'],'INCOMPLETE')
    def test_correction(self):
        self.reg.advance(capture(self.t,self.e),{'X':self.b});self.reg.advance(capture(self.t+STEP),{'X':[bar(400,109.)]});self.reg.advance(capture(self.t+2*STEP),{'X':[bar(400,108.),bar(401,107.)]});self.assertEqual(read_events(self.path)[0]['post_reason'],'CAPTURED_BAR_CHANGED');self.assertEqual(read_post('X',self.path)[0]['close'],109.)
    def test_excursions_and_invalidations(self):
        p=[dict(bar(400,111.),timestamp=self.t+STEP),dict(bar(401,108.),timestamp=self.t+2*STEP)];self.assertEqual(transitions(self.e,p)[0]['stage'],'INVALIDATED');out=excursions(self.e,p,self.e['published_ms']);self.assertEqual(len(out),2);self.assertEqual(out[1]['entry_open_ms'],self.t+STEP)
    def test_seed_mismatch_rollback(self):
        with self.assertRaises(ValueError):self.reg.advance(capture(self.t,dict(self.e,h2_rsi=0)),{'X':self.b})
        self.assertFalse(read_events(self.path))
    def test_worker_no_extra_reads_and_status(self):
        a,b=ready(symbols=1),ready(symbols=1)
        for c in (a,b):put(c,SYMS[0],TARGET)
        x=Worker(a,SYMS[:1],adaptive_close=True,symbol_early=True,pump_p02=True,pump_registry=self.reg);y=Worker(b,SYMS[:1],adaptive_close=True,symbol_early=True,pump_p02=True)
        tick(x,TARGET+1000);tick(y,TARGET+1000);self.assertEqual(a.reads,b.reads);self.assertEqual(get(a,STATUS)['phase'],'OK')

    def test_worker_actual_publication_capture(self):
        from engine.live.data.rsi_market_service import symbol_key
        a=ready(symbols=1);sym=SYMS[0];put(a,sym,TARGET)
        w=Worker(a,[sym],adaptive_close=True,symbol_early=True,pump_p02=True,pump_registry=self.reg)
        tick(w,TARGET+1000);target=TARGET+STEP;put(a,sym,target)
        def fake(symbol,bars,rsis,t):
            e=dict(self.e,event_id='LIVE_X',symbol=symbol,h1_ms=t-4*STEP,h2_ms=t,close_ms=t,h2_rsi=rsis[-1],evidence=[dict(bars[-1],timestamp=t,rsi=rsis[-1])])
            return dict(status='OK',events=[e])
        with patch('engine.live.data.rsi_pump_p02_live_v1.scan_profile',side_effect=fake):tick(w,target+1000)
        saved=read_events(self.path)[0];self.assertEqual(saved['event_id'],'LIVE_X');self.assertEqual(saved['published_ms'],target+1000);self.assertEqual(saved['origin'],'LIVE_PUBLISHED');self.assertEqual(get(a,symbol_key(sym))['pump_p02']['new_events'][0]['event_id'],'LIVE_X')
    def test_storage_guard_and_stage_error(self):
        r=P02Registry(self.path,min_free=0,max_bytes=0)
        with self.assertRaises(OSError):r.advance(capture(self.t,self.e),{'X':self.b})
        a=ready(symbols=1);put(a,SYMS[0],TARGET)
        w=Worker(a,SYMS[:1],adaptive_close=True,symbol_early=True,pump_p02=True,pump_registry=r)
        with self.assertLogs('rsi-market',level='ERROR'):tick(w,TARGET+1000)
        self.assertEqual(get(a,STATUS)['phase'],'ERROR');self.assertEqual(w.failed,1)
    def test_chart_pre_post(self):
        from dashboard.views.rsi_pump_p02_live_view import make_chart
        e=dict(self.e,h1_price=109.,h2_price=110.1)
        p=[dict(bar(400,108.),timestamp=self.t+STEP,rsi=40.)]
        self.assertEqual(max(make_chart(e).data[0].x).timestamp()*1000,self.t)
        self.assertEqual(max(make_chart(e,p).data[0].x).timestamp()*1000,self.t+STEP)

if __name__=='__main__':unittest.main()

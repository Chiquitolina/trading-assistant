import json
import tempfile
import unittest
from pathlib import Path
from engine.live.data import market_data_watchdog as w
from dashboard.services.system_health_panel import summary

NOW=1796163500000

class WatchdogTests(unittest.TestCase):
    def sample(self, now=NOW, phase='READY'):
        proc=dict(id=33,pid=123,uptime=NOW-900000,status='online',valid=True,restarts=0)
        snap=dict(status=dict(service_id='p',phase=phase,updated_at=now,running=True,core_ws_connected=True,histories_loaded=1740,bootstrap_buffering=False),heartbeat=dict(service_id='p',timestamp=now),lock='p',replay=False,ttl=15,candles={s:dict(close_timestamp=now-30000) for s in w.SYMBOLS})
        return proc,snap
    def test_healthy(self):
        p,s=self.sample(); self.assertEqual(w.Policy().assess(NOW,p,s)['state'],'ONLINE')
    def test_heartbeat_missing_three(self):
        p,s=self.sample(); s['heartbeat']={}; s['ttl']=-2; pol=w.Policy()
        for i in range(3): out=pol.assess(NOW+i*10000,p,s)
        self.assertEqual(out['consecutive'],3); self.assertTrue(out['actionable'])
    def test_all_stale_with_fresh_heartbeat(self):
        p,s=self.sample(); s['candles']={x:dict(close_timestamp=NOW-200000) for x in w.SYMBOLS}
        self.assertEqual(w.Policy().assess(NOW,p,s)['reason'],'ALL_SENTINELS_STALE')
    def test_partial_no_restart(self):
        p,s=self.sample(); s['candles']['BTCUSDT']={}; self.assertFalse(w.Policy().assess(NOW,p,s)['actionable'])
    def test_boot_grace(self):
        p,s=self.sample(); p['uptime']=NOW-1000; s['ttl']=-2
        self.assertEqual(w.Policy().assess(NOW,p,s)['reason'],'STARTUP_GRACE')
    def test_boot_progress(self):
        p,s=self.sample(phase='LOADING_HISTORY'); pol=w.Policy(); pol.assess(NOW,p,s)
        p,s=self.sample(NOW+300000,'LOADING_HISTORY'); s['status']['histories_loaded']=1741
        self.assertFalse(pol.assess(NOW+300000,p,s)['actionable'])
    def test_boot_stalled(self):
        p,s=self.sample(phase='LOADING_HISTORY'); pol=w.Policy(); pol.assess(NOW,p,s)
        p,s=self.sample(NOW+300000,'LOADING_HISTORY'); self.assertEqual(pol.assess(NOW+300000,p,s)['reason'],'PHASE_STALLED')
    def test_replay(self):
        p,s=self.sample(); s['replay']=True; s['ttl']=-2; self.assertFalse(w.Policy().assess(NOW,p,s)['actionable'])
    def test_stopped(self):
        p,s=self.sample(); p['status']='stopped'; self.assertFalse(w.Policy().assess(NOW,p,s)['actionable'])
    def test_owner_mismatch(self):
        p,s=self.sample(); s['lock']='foreign'; self.assertFalse(w.Policy().assess(NOW,p,s)['actionable'])
    def test_identity_change_resets(self):
        p,s=self.sample(); s['ttl']=-2; pol=w.Policy(); pol.assess(NOW,p,s); pol.assess(NOW,p,s); p['pid']=456
        self.assertEqual(pol.assess(NOW,p,s)['consecutive'],1)
    def test_restart_budget(self):
        self.assertFalse(w.budget([1000],1100)); self.assertTrue(w.budget([1000],1900)); self.assertFalse(w.budget([1000,1900,2800],3700))
    def test_action_gate(self):
        r=dict(actionable=True,consecutive=3)
        self.assertTrue(w.should_restart(True,False,True,r))
        for auto,paused,allowed in [(False,False,True),(True,True,True),(True,False,False)]:
            self.assertFalse(w.should_restart(auto,paused,allowed,r))
        self.assertFalse(w.should_restart(True,False,True,dict(actionable=True,consecutive=2)))
    def test_old_epoch_not_actionable(self):
        p,s=self.sample(); s['heartbeat']['timestamp']=p['uptime']-1
        # Old heartbeat is stale and cannot be mistaken for fresh health.
        self.assertNotEqual(w.Policy().assess(NOW,p,s)['state'],'ONLINE')
    def test_attempt_file(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'attempts.json'; values=[time.time()-1]; w.save_attempts(p,values); self.assertEqual(w.load_attempts(p),values)
    def test_pm2_exact_target(self):
        row={'name':w.NAME,'pm_id':33,'pid':123,'pm2_env':dict(pm_exec_path='/usr/bin/python3',pm_cwd=str(w.ROOT),args=['-u','-m','engine.live.data.market_data_service'],status='online',pm_uptime=NOW-1000000)}
        self.assertTrue(w.target([row])['valid']); self.assertIsNone(w.target([row,row])); row['pm2_env']['args']=['other']; self.assertFalse(w.target([row])['valid'])
    def test_dashboard_stale_data_not_green(self):
        p,s=self.sample(); raw={w.PREFIX+'status':json.dumps(dict(s['status'],symbols=290)),w.PREFIX+'heartbeat':json.dumps(s['heartbeat']),w.PREFIX+'producer-lock':'p'}
        for sym,c in s['candles'].items(): raw[w.PREFIX+'last-closed:'+sym+':1m']=json.dumps(c)
        raw[w.WATCH_KEY]=json.dumps(dict(state='ONLINE',updated_ms=NOW-100000))
        raw['rsi-market:v343:health']=json.dumps(dict(phase='RUNNING',source_id='old',updated_ms=NOW))
        d=summary(raw,15,NOW); self.assertTrue(d['ready']); self.assertEqual(d['watchdog'],'UNKNOWN'); self.assertFalse(d['rsi_current']); self.assertEqual(d['rows'][0]['Live'],'NO VERIFICADO')
    def test_dashboard_current_run_and_research_failure(self):
        p,s=self.sample(); raw={w.PREFIX+'status':json.dumps(dict(s['status'],symbols=290)),w.PREFIX+'heartbeat':json.dumps(s['heartbeat']),w.PREFIX+'producer-lock':'p'}
        for sym,c in s['candles'].items(): raw[w.PREFIX+'last-closed:'+sym+':1m']=json.dumps(c)
        raw['rsi-market:v343:health']=json.dumps(dict(phase='RUNNING',source_id='p',run_id='r',updated_ms=NOW))
        live=dict(source_id='p',run_id='r',job_seq=1,close_ms=NOW-30000,received=290,expected=290)
        raw['rsi-market:v341:live:1m']=json.dumps(live); raw['rsi-market:v341:research:1m']=json.dumps(dict(live,phase='ERROR',stages={'structures':'ERROR'}))
        d=summary(raw,15,NOW); self.assertEqual(d['rows'][0]['Live'],'OK'); self.assertEqual(d['rows'][0]['Structures'],'ERROR')
        raw['rsi-market:v341:research:1m']=json.dumps(dict(live,job_seq=0,phase='OK',stages={'structures':'OK'})); self.assertEqual(summary(raw,15,NOW)['rows'][0]['Structures'],'—')

if __name__=='__main__': unittest.main()

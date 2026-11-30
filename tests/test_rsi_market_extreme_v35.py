import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
import numpy as np
from engine.live.data.rsi_market_replay import open_archive
from engine.live.data.rsi_market_extreme import (STEP, load, episodes, describe, statistics, threshold_grid, simulate, inspector)
from dashboard.views.rsi_market_extreme_chart import chart

class ExtremeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'archive.sqlite3'
        self.db=sqlite3.connect(self.path); self.db.execute('CREATE TABLE snapshots(tf TEXT,close_ms INTEGER,payload BLOB,PRIMARY KEY(tf,close_ms))')
    def tearDown(self): self.db.close(); self.tmp.cleanup()
    def save(self,i,rows,delay=8000):
        ts=i*STEP
        s=dict(version=1,tf='1m',close_ms=ts,generated_ms=ts+delay,expected=len(rows),received=len(rows),rows=[dict(symbol=name,price=p,rsi_6=r,rsi_9=50) for name,p,r in rows])
        with self.db: self.db.execute('INSERT OR REPLACE INTO snapshots VALUES(?,?,?)',('1m',ts,gzip.compress(json.dumps(s).encode())))
    def data(self,start=1,end=10,period=6):
        with open_archive(self.path) as c: return load(c,start*STEP,end*STEP,period)
    def single(self,rsis,prices=None):
        for i,r in enumerate(rsis,1):
            if r is not None: self.save(i,[('A',prices[i-1] if prices else 100,r)])
    def test_episode_dedup_and_sides(self):
        self.single([50,95,97,94,95,3,2,4,3,50]); d=self.data()
        short,u=episodes(d,'SHORT',95); long,v=episodes(d,'LONG',3)
        self.assertEqual([e['close_ms']//STEP for e in short],[2,5]); self.assertEqual([e['close_ms']//STEP for e in long],[6,9]); self.assertEqual((u,v),(0,0))
    def test_gap_unknown_and_boundary(self):
        self.single([95,97,50,95,None,96,95,50,97,50]); d=self.data(2,10)
        ev,u=episodes(d,'SHORT',95); self.assertEqual([e['close_ms']//STEP for e in ev],[4,9]); self.assertEqual(u,1)
        ev,u=episodes(self.data(),'SHORT',95); self.assertEqual(u,2)
    def test_missing_asset_not_bridged(self):
        self.save(1,[('A',100,50)]); self.save(2,[('A',100,96)]); self.save(3,[('B',100,50)]); self.save(4,[('A',90,96)])
        d=self.data(1,4); ev,u=episodes(d,'SHORT',95); self.assertEqual(u,1); self.assertEqual(len(ev),1)
        row=describe(d,ev)[0]; self.assertEqual(row['available_post'],0); self.assertIsNone(row['return_1']); self.assertIsNone(statistics([row],1,.3)['hit_pct'])
    def test_directional_and_time_to_hit(self):
        self.single([50,96,80,60,50,2,20,40,50,50],[100,100,100.2,99.6,99,100,100.2,100.6,100,100]); d=self.data()
        rows=describe(d,episodes(d,'SHORT',95)[0]+episodes(d,'LONG',3)[0]); a,b=rows
        self.assertAlmostEqual(a['return_2'],.4); self.assertAlmostEqual(a['mae_close_2'],.2); self.assertEqual(a['time_2_0.3'],2)
        self.assertAlmostEqual(b['mfe_close_2'],.6); self.assertEqual(b['time_2_0.3'],2)
        self.assertEqual(statistics(rows,2,.3)['hits'],2); self.assertEqual(statistics(rows,5,.3)['complete'],1)
    def test_grid_independent_thresholds(self):
        self.single([50,94,96,97,50,95,50,50,50,50]); d=self.data(); rows=threshold_grid(d,1,.3)
        g={r['threshold']:r for r in rows if r['side']=='SHORT'}
        self.assertEqual(g[94]['episodes'],2); self.assertEqual(g[97]['episodes'],1); self.assertEqual(g[99]['episodes'],0)
    def test_sim_entry_next_close_cost_and_actual_exit(self):
        self.single([50,96,80,60,50,50,50,50,50,50],[100,100,102,101,101,101,101,101,101,101]); d=self.data(); ev=episodes(d,'SHORT',95)[0]
        s=simulate(d,ev,5,.3,.5,.12); t=s['trades'][0]
        self.assertEqual((t['entry_ms'],t['exit_ms'],t['entry_price'],t['exit_price'],t['reason']),(3*STEP,4*STEP,102,101,'TP_CLOSE'))
        self.assertAlmostEqual(t['net_pct'],100/102-.12); self.assertAlmostEqual(s['equity'],1000*(1+t['net_pct']/100))
    def test_sim_slot_tie_and_no_future_selection(self):
        for i in range(1,8): self.save(i,[('B',100-i,96 if i==2 else 50),('A',100+i,96 if i in (2,4) else 50)])
        d=self.data(1,7); ev=episodes(d,'SHORT',95)[0]; s=simulate(d,ev,3,5,5,0)
        self.assertEqual(s['trades'][0]['symbol'],'A'); self.assertEqual(s['skipped_busy'],2)
    def test_late_revision_no_fill(self):
        self.save(1,[('A',100,50)]); self.save(2,[('A',100,96)],delay=STEP); self.save(3,[('A',100,50)]); d=self.data(1,3)
        s=simulate(d,episodes(d,'SHORT',95)[0]); self.assertEqual(s['missed_entry'],1); self.assertFalse(s['trades'])
    def test_gap_open_position_stops(self):
        self.single([50,96,80,None,50,97,80,50,50,50]); d=self.data(); s=simulate(d,episodes(d,'SHORT',95)[0])
        self.assertIsNotNone(s['unresolved']); self.assertEqual(s['not_evaluated'],1); self.assertFalse(s['trades']); self.assertEqual(s['equity'],1000)
    def test_no_future_and_chart(self):
        self.single([50,96,60,50,50]); d=self.data(1,3); e=episodes(d,'SHORT',95)[0][0]
        self.assertEqual(len(inspector(d,e,1,30)),3); self.assertEqual(len(inspector(d,e,1,0)),2)
        fig=chart(d,e,1,0,3,95); self.assertEqual(len(fig.data[0].x),2); self.assertEqual(len(fig.data[1].x),2)
        self.assertIsNone(describe(d,[e])[0]['return_2'])
    def test_readonly_and_period(self):
        self.single([50,96,20]); d=self.data(1,3,9); self.assertFalse(episodes(d,'SHORT',95)[0]);
        with open_archive(self.path) as c:
            with self.assertRaises(sqlite3.Error): c.execute('DELETE FROM snapshots')
            with self.assertRaises(ValueError): load(c,STEP,STEP*10081)

if __name__=='__main__': unittest.main()

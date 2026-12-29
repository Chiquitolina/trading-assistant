import unittest
from pathlib import Path
import hashlib
import pandas as pd
import numpy as np
from services.store import Store,duckdb
from services.metrics import weighted, barriers, replay_state, sampled_paths,flow_panel

class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=Store(engine='arrow')
    def equal(self,a,b,keys):
        a=a.sort_values(keys).reset_index(drop=True)
        b=b.sort_values(keys).reset_index(drop=True)
        pd.testing.assert_frame_equal(a[b.columns],b,check_dtype=False,rtol=1e-10,atol=1e-12)
    def test_manifest_integrity(self):
        for key,v in self.s.manifest.items():
            self.assertEqual(hashlib.sha256((self.s.root/(key+'.parquet')).read_bytes()).hexdigest(),v['parquet_sha256'])
    def test_coverage(self):
        d=self.s.read('coverage')
        self.assertEqual(d.status.eq('verified').sum(),95)
        self.assertEqual(d.rows.sum(),4078950)
        self.assertEqual(len(self.s.symbols('COIN')),71)
        self.assertEqual(len(self.s.symbols('Todos')),95)
        cat=self.s.read('instrument_catalog')
        self.assertEqual(cat.has_eligible_references.sum(),88)
        self.assertEqual(cat.loc[cat.underlying_type.eq('COIN'),'has_eligible_references'].sum(),64)
    def test_horizon_full(self):
        self.equal(weighted(self.s.read('daily'),['horizon']),self.s.read('horizon_summary'),['horizon'])
    def test_horizon_coin(self):
        self.equal(weighted(self.s.read('daily',[('symbol','in',self.s.symbols('COIN'))]),['horizon']),self.s.read('horizon_crypto_only'),['horizon'])
    def test_day(self):
        self.equal(weighted(self.s.read('daily'),['day','horizon']),self.s.read('day_summary'),['day','horizon'])
    def test_symbol(self):
        self.equal(weighted(self.s.read('daily'),['symbol','horizon']),self.s.read('symbol_summary'),['symbol','horizon'])
    def test_barriers(self):
        d=barriers(self.s.read('barriers'))
        self.assertTrue((d[['up_first','down_first','ambiguous','neither']].sum(axis=1)==d.n).all())
        self.assertEqual(len(d),72)
        self.equal(d,self.s.read('barrier_summary'),['horizon','barrier_pct'])
    def test_cohort_full(self):
        d=weighted(self.s.read('cohorts'),['cohort','horizon'])
        self.equal(d,self.s.read('cohort_summary').drop(columns=['days','lo','hi']),['cohort','horizon'])
    def test_cohort_coin(self):
        d=weighted(self.s.read('cohorts',[('symbol','in',self.s.symbols('COIN'))]),['cohort','horizon'])
        self.equal(d,self.s.read('cohort_crypto_only'),['cohort','horizon'])
    def test_sample_paths(self):
        d=self.s.read('sample_paths');self.assertEqual(len(d),831345)
        self.equal(sampled_paths(d),self.s.read('sample_path_summary'),['horizon','barrier_type','order'])
    def test_candles(self):
        c=self.s.read('candles')
        self.assertEqual(len(c),271930)
        self.assertTrue((c.available_at-c.open_ms==900000).all())
        self.assertTrue((c['count']==15).all())
        self.assertFalse(c.duplicated(['symbol','open_ms']).any())
        self.assertTrue((c.high>=c[['open','close','low']].max(axis=1)).all())
        self.assertTrue((c.low<=c[['open','close','high']].min(axis=1)).all())
    def test_replay_prefix(self):
        for step in [0,1,4,48,95,96]:
            t,c,f=replay_state(self.s,'BTCUSDT','2026-11-01',step)
            self.assertTrue((c.available_at<=t).all())
            self.assertTrue((f.time==t).all())
            self.assertEqual(len(c),step)
            self.assertNotIn('ret',f.columns)
        t,c,f=replay_state(self.s,'BTCUSDT','2026-11-01',3)
        _,longer,_=replay_state(self.s,'BTCUSDT','2026-11-01',20)
        pd.testing.assert_frame_equal(c,longer.iloc[:len(c)])
    def test_replay_only_allowed_tables(self):
        class Guard:
            def __init__(self,s):self.s=s
            def candles(self,symbol,day,cutoff):return self.s.candles(symbol,day,cutoff)
            def flow(self,day,cutoff):return self.s.flow(day,cutoff)
            def read(self,*a,**k):raise AssertionError('Forbidden table')
        replay_state(Guard(self.s),'BTCUSDT','2026-11-01',10)
    def test_flow_recompute_full(self):
        f=self.s.flow('2026-11-02')
        a=flow_panel(f)
        for c in ['breadth','dispersion','rank_quote_pct','panel_n']:
            np.testing.assert_allclose(a[c],f[c],equal_nan=True)
    def test_filters(self):
        self.assertTrue(self.s.read('daily',[('symbol','in',[])]).empty)
        with self.assertRaises(ValueError):self.s.read('../private')
        with self.assertRaises(ValueError):self.s.read('daily',[('bad','=',1)])
    @unittest.skipIf(duckdb is None,'DuckDB no instalado')
    def test_duckdb_arrow_parity(self):
        q=Store(engine='duckdb')
        for table,filters,keys in [
          ('daily',[('symbol','in',['BTCUSDT','ETHUSDT']),('horizon','=',15)],['symbol','day','horizon']),
          ('candles',[('symbol','=','BTCUSDT'),('available_at','<=',1793494800000)],['symbol','open_ms']),
          ('barriers',[('symbol','=','BTCUSDT')],['symbol','barrier_pct','horizon'])]:
            self.equal(q.read(table,filters),self.s.read(table,filters),keys)

if __name__=='__main__':unittest.main()

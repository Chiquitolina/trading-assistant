"""Integration tests over released pilot; no network."""
import unittest
from pathlib import Path
import pandas as pd,numpy as np
from v13.store import metadata,csv,explore,candles,replay_context,raw_root
class Real(unittest.TestCase):
 def test_explorer(self):
    m=metadata();self.assertIsNotNone(m)
    for split in ['explore','check']:
      for h in [15,60]:
        a=explore(split,h,[]);b=csv('conditional').query("split==@split and horizon==@h and condition=='Baseline'").iloc[0]
        self.assertEqual(a.n.sum(),b.n)
        np.testing.assert_allclose((a.range_pct*a.n).sum()/a.n.sum(),b.range_pct)
 def test_replay_real(self):
    m=metadata();s='BTCUSDT';start=int(pd.Timestamp('2026-09-02',tz='UTC').timestamp()*1000)
    if not (raw_root()/'symbol=BTCUSDT'/'month=2026-09'/'data.parquet').exists():self.skipTest('Raw data not staged')
    for i in [0,1,60,1440]:
      a=candles(s,'2026-09-02',start+i*60000)
      self.assertEqual(len(a),i)
      self.assertTrue((a.available_at<=start+i*60000).all())
    c=replay_context(start+360*60000);self.assertGreater(len(c),0);self.assertTrue((c.available_at==start+360*60000).all());self.assertNotIn('range_pct',c.columns)
 def test_ui_new(self):
    from streamlit.testing.v1 import AppTest
    root=Path(__file__).resolve().parents[2]
    for name in ['v13_explorer.py','v13_research.py','v13_replay.py']:
      with self.subTest(page=name):
        a=AppTest.from_file(str(root/'pages'/name),default_timeout=90).run()
        self.assertEqual(len(a.exception),0,[e.message for e in a.exception])
 def test_sql_allowlist(self):
    with self.assertRaises(ValueError):explore('check',15,['1=1;DROP TABLE test'])

class Compact(unittest.TestCase):
 def test_full_compact(self):
    import v13.store as s
    if not s.compact_available():self.skipTest('Full compact dataset not packaged')
    d=pd.read_csv(s.ROOT/'full_results'/'conditional.csv')
    for split in ['explore','check']:
      for h in [15,60]:
        for condition in ['Baseline','Flow quintil superior','ER alta']:
          a=s.explore_compact(split,h,[] if condition=='Baseline' else [condition])
          b=d[(d.split==split)&(d.horizon==h)&(d.condition==condition)].iloc[0]
          self.assertEqual(a.n.sum(),b.n)
          np.testing.assert_allclose((a.range_pct*a.n).sum()/a.n.sum(),b.range_pct,rtol=1e-8)

if __name__=='__main__':unittest.main()

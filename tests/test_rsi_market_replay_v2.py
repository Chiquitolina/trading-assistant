import tempfile
import unittest
import sqlite3
import gzip
import json
from pathlib import Path
from engine.live.data.rsi_market_replay import open_archive,catalog,closes,exact,matrix_at,history

STEP=60000

def snapshot(tf,ts,values=(80,20),expected=2):
    return dict(version=1,tf=tf,close_ms=ts,generated_ms=ts+8000,expected=expected,received=len(values),source_id='test',rows=[dict(symbol=s,rsi_6=v,delta_6=1,price=100) for s,v in zip(('BTCUSDT','ETHUSDT'),values)])

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'history.sqlite3'
        self.db=sqlite3.connect(self.path); self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('CREATE TABLE snapshots(tf TEXT, close_ms INTEGER,payload BLOB,PRIMARY KEY(tf,close_ms))')
    def tearDown(self): self.db.close(); self.tmp.cleanup()
    def save(self,s):
        with self.db: self.db.execute('INSERT OR REPLACE INTO snapshots VALUES(?,?,?)',(s['tf'],s['close_ms'],gzip.compress(json.dumps(s).encode())))
    def test_read_missing_never_creates(self):
        p=self.path.parent/'not-created.sqlite'
        with self.assertRaises(sqlite3.Error):
            with open_archive(p): pass
        self.assertFalse(p.exists())
    def test_read_only(self):
        with open_archive(self.path) as c:
            with self.assertRaises(sqlite3.Error): c.execute('DELETE FROM snapshots')
    def test_catalog_and_day_bounds(self):
        for i in [1,2,3]: self.save(snapshot('1m',i*STEP))
        with open_archive(self.path) as c:
            self.assertEqual(catalog(c)['1m'],dict(first=STEP,last=3*STEP,count=3)); self.assertEqual(closes(c,'1m',STEP,3*STEP),[STEP,2*STEP])
    def test_matrix_never_future_or_stale(self):
        for tf,ts in [('1m',7*STEP),('5m',5*STEP),('5m',10*STEP),('15m',15*STEP)]: self.save(snapshot(tf,ts))
        with open_archive(self.path) as c:
            self.assertEqual(matrix_at(c,7*STEP)['5m']['close_ms'],5*STEP); self.assertIsNone(matrix_at(c,7*STEP)['15m']); self.assertIsNone(matrix_at(c,11*STEP)['1m'])
    def test_history_gap_and_future(self):
        for i in [1,3,4]: self.save(snapshot('1m',i*STEP))
        with open_archive(self.path) as c: rows=history(c,'1m',3*STEP,6,15,85,'BTCUSDT',3)
        self.assertEqual([r['close_ms'] for r in rows],[STEP,2*STEP,3*STEP]); self.assertFalse(rows[1]['available']); self.assertNotIn('mean',rows[1]); self.assertEqual(rows[-1]['asset_rsi'],80)
    def test_partial_coverage_and_thresholds(self):
        self.save(snapshot('1m',STEP,(90,),expected=2))
        with open_archive(self.path) as c: r=history(c,'1m',STEP,6,15,85,'ETHUSDT',1)[0]
        self.assertEqual((r['coverage'],r['overbought'],r['oversold'],r['breadth']),(50,100,0,100)); self.assertIsNone(r['asset_rsi'])
    def test_invalid_identity(self):
        s=snapshot('1m',STEP); s['version']=2; self.save(s)
        with open_archive(self.path) as c:
            with self.assertRaises(ValueError): exact(c,'1m',STEP)
    def test_duplicate_symbols(self):
        s=snapshot('1m',STEP); s['rows'][1]['symbol']='BTCUSDT'; self.save(s)
        with open_archive(self.path) as c:
            with self.assertRaises(ValueError): exact(c,'1m',STEP)
    def test_latest_revision(self):
        self.save(snapshot('1m',STEP)); self.save(snapshot('1m',STEP,(90,10)))
        with open_archive(self.path) as c: self.assertEqual(exact(c,'1m',STEP)['rows'][0]['rsi_6'],90)
    def test_bounds(self):
        with open_archive(self.path) as c:
            with self.assertRaises(ValueError): history(c,'1m',STEP,6,15,85,'BTCUSDT',241)
            with self.assertRaises(ValueError): exact(c,'1m',STEP+1)
            with self.assertRaises(ValueError): closes(c,'1m',0,86400001)

if __name__=='__main__': unittest.main()

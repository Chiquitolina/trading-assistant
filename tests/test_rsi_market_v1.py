import gzip
import json
import tempfile
import time
import unittest
from pathlib import Path
from engine.live.data.rsi_market_core import *
from engine.live.data.rsi_market_service import Worker, Archive, load_symbols
from engine.live.data.redis_market_data_protocol import history_key, STATUS_KEY, HEARTBEAT_KEY, REPLAY_CLOCK_KEY

STEP=60000

def bar(i,p=100,s='BTCUSDT',tf='1m'):
    return dict(type='closed_candle',symbol=s,timeframe=tf,timestamp=i*TF_MS[tf],open=p,high=p+1,low=p-1,close=p,volume=10,quoteVolume=1000)

class FakeRedis:
    def __init__(self): self.data={}; self.history={}; self.reads=0
    def mget(self,keys): return [self.data.get(k) for k in keys]
    def set(self,k,v,**kw): self.data[k]=v
    def pipeline(self,transaction=False):
        parent=self
        class P:
            def __init__(self): self.keys=[]
            def lrange(self,k,a,b): self.keys.append(k)
            def execute(self):
                parent.reads+=len(self.keys)
                return [parent.history.get(k,[]) for k in self.keys]
        return P()

class TestRSI(unittest.TestCase):
    def test_wilder_known_example(self):
        prices=[44.34,44.09,44.15,43.61,44.33,44.83,45.10,45.42,45.84,46.08,45.89,46.03,45.61,46.28,46.28,46.00]
        values=wilder(prices,14)
        self.assertAlmostEqual(values[14],70.464135,places=5)
        self.assertAlmostEqual(values[15],66.249619,places=5)
    def test_extremes_flat(self):
        self.assertEqual(wilder(list(range(30)),14)[-1],100)
        self.assertEqual(wilder(list(range(30,0,-1)),14)[-1],0)
        self.assertEqual(wilder([10]*30,14)[-1],50)
        self.assertIsNone(wilder([10]*14,14)[-1])
    def test_future_and_missing_target(self):
        data=[bar(i,100+i) for i in range(30)]
        self.assertEqual(len(closed_suffix(data,'BTCUSDT','1m',20*STEP)),20)
        self.assertEqual(closed_suffix(data,'BTCUSDT','1m',31*STEP),[])
    def test_gap(self):
        data=[bar(i) for i in range(30) if i!=20]
        self.assertEqual(len(closed_suffix(data,'BTCUSDT','1m',30*STEP)),9)
    def test_duplicates(self):
        data=[bar(i) for i in range(30)]
        self.assertEqual(len(closed_suffix(data+[bar(29)],'BTCUSDT','1m',30*STEP)),30)
        self.assertEqual(closed_suffix(data+[bar(29,101)],'BTCUSDT','1m',30*STEP),[])
    def test_invalid(self):
        data=[bar(i) for i in range(30)]; data[-1]['high']=0
        self.assertEqual(closed_suffix(data,'BTCUSDT','1m',30*STEP),[])
    def test_wrong_symbol_tf_and_open(self):
        data=[bar(i) for i in range(30)]
        for changed in [dict(symbol='ETHUSDT'),dict(timeframe='5m'),dict(type='price'),dict(close_timestamp=0)]:
            copy=dict(data[-1],**changed)
            self.assertEqual(closed_suffix(data[:-1]+[copy],'BTCUSDT','1m',30*STEP),[])
    def test_boundary(self):
        self.assertEqual(boundary(60_000+7999,'1m'),0)
        self.assertEqual(boundary(60_000+8000,'1m'),60_000)
    def test_metrics(self):
        rows=[{'rsi_6':90,'delta_6':1},{'rsi_6':10,'delta_6':-1},{'rsi_6':None,'delta_6':None}]
        m=metrics(rows,6,15,85)
        self.assertEqual((m['valid'],m['above50'],m['overbought'],m['oversold']),(2,50,1,1))
    def test_summary_volume(self):
        bars=closed_suffix([bar(i,100+i,tf='1h') for i in range(30)],'BTCUSDT','1h',30*TF_MS['1h'])
        r=summarize('BTCUSDT','1h',bars)
        self.assertEqual(r['volume_24h'],24000)
        self.assertAlmostEqual(r['return_1h'],100*(129/128-1))
        self.assertEqual(r['rsi_21'],100)
    def test_worker_partial_retry_no_intravela_and_replay(self):
        c=FakeRedis(); c.data[STATUS_KEY]=json.dumps(dict(phase='READY',running=True,timeframes=['1m'],service_id='test',symbols=2)); c.data[HEARTBEAT_KEY]='1'
        c.history[history_key('BTCUSDT','1m')]=[bar(i) for i in range(30)]
        w=Worker(c,['BTCUSDT','ETHUSDT']); now=30*STEP+8000; w.tick(now)
        snap=json.loads(c.data[snapshot_key('1m')]); self.assertEqual(snap['missing'],['ETHUSDT']); self.assertEqual(snap['close_ms'],30*STEP)
        c.history[history_key('ETHUSDT','1m')]=[bar(i,s='ETHUSDT') for i in range(30)]
        w.tick(now+20000); self.assertEqual(json.loads(c.data[snapshot_key('1m')])['received'],2)
        reads=c.reads; w.tick(now+21000); self.assertEqual(c.reads,reads)
        c.data[REPLAY_CLOCK_KEY]='replay'; w.tick(now+60000); self.assertEqual(json.loads(c.data[PREFIX+':status'])['phase'],'REPLAY_BLOCKED')
    def test_archive_upsert(self):
        with tempfile.TemporaryDirectory() as d:
            a=Archive(Path(d)/'test.sqlite',7); now=int(time.time()*1000)
            a.save(dict(tf='1m',close_ms=now,received=1)); a.save(dict(tf='1m',close_ms=now,received=2)); rows=a.db.execute('SELECT payload FROM snapshots').fetchall(); self.assertEqual(len(rows),1); self.assertEqual(json.loads(gzip.decompress(rows[0][0]))['received'],2); a.db.close()

if __name__=='__main__': unittest.main()

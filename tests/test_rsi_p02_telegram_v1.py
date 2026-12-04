import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from engine.live.data import rsi_p02_telegram_v1 as m

T=1_796_300_000_000

def event():
    return dict(event_id='X:1',symbol='XUSDT',profile='P02',stage='FORMATION',tf=1,origin='LIVE_PUBLISHED',close_ms=T,published_ms=T+500,h2_price=10,h1_rsi=97,h2_rsi=88,delta_rsi=9,pump_pct=15,extension_pct=.8,gap_bars=5)

def bar(i,high=9,origin='CAPTURED_CLOSE'):
    return dict(timestamp=T+i*m.STEP,high=high,origin=origin,observed_close_ms=T+i*m.STEP)

class TestP02Telegram(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.reg=Path(self.temp.name)/'reg.sqlite';self.state=Path(self.temp.name)/'state.sqlite'
        with sqlite3.connect(self.reg) as c:
            c.executescript('CREATE TABLE events(event_id TEXT,close_ms INTEGER,payload TEXT,state TEXT);CREATE TABLE post(event_id TEXT,close_ms INTEGER,payload TEXT);')
            c.execute('INSERT INTO events VALUES (?,?,?,?)',('X:1',T,json.dumps(event()),'TRACKING'))
        m.setup(self.state,T-1)
    def bars(self,*bars):
        with sqlite3.connect(self.reg) as c:
            for b in bars:c.execute('INSERT INTO post VALUES (?,?,?)',('X:1',b['timestamp'],json.dumps(b)))
    def get(self,now=T+61_000,activation=T-1,stages=m.STAGES):
        return m.candidates(self.reg,now,activation,120_000,stages)
    def test_formation_and_confirmations(self):
        self.bars(bar(1),bar(2))
        self.assertEqual([x[1] for x in self.get(T+121_000)],['CONFIRM_1','CONFIRM_2'])
        self.assertEqual([x[1] for x in self.get()],['FORMATION','CONFIRM_1'])
    def test_invalidated_equal_and_gap(self):
        self.assertEqual(list(m.stage_times(event(),[bar(1,10),bar(2)])),[('FORMATION',T)])
        self.assertEqual(list(m.stage_times(event(),[bar(2)])),[('FORMATION',T)])
    def test_recovered_not_alerted(self):
        self.bars(bar(1,origin='RECOVERED_HISTORY'),bar(2))
        self.assertEqual([x[1] for x in self.get(T+120_000)],['FORMATION'])
    def test_activation_and_staleness(self):
        self.bars(bar(1))
        self.assertEqual([x[1] for x in self.get(activation=T+1)],['CONFIRM_1'])
        self.assertEqual(self.get(T+181_000),[])
        self.assertEqual(m.setup(self.state,T+900_000),T-1)
    def test_stage_selection(self):
        self.bars(bar(1));self.assertEqual([x[1] for x in self.get(stages=('CONFIRM_1',))],['CONFIRM_1'])
    def test_dedup_after_restart(self):
        calls=[];send=lambda text:(calls.append(text) or ('SENT',123))
        item=self.get()[0]
        self.assertEqual(m.deliver(self.state,item,T+1000,120_000,send),'SENT')
        self.assertEqual(m.deliver(self.state,item,T+2000,120_000,send),'SKIP')
        self.assertEqual(len(calls),1); self.assertIn('XUSDT',calls[0]);self.assertIn('97.00',calls[0])
    def test_ambiguous_never_retries(self):
        item=self.get()[0]
        self.assertEqual(m.deliver(self.state,item,T+1000,120_000,lambda _:('UNCERTAIN',None)),'UNCERTAIN')
        self.assertEqual(m.deliver(self.state,item,T+2000,120_000,lambda _:self.fail()),'SKIP')
    def test_rate_limit(self):
        item=self.get()[0]
        with patch.object(m,'now_ms',return_value=T+1000):
            self.assertEqual(m.deliver(self.state,item,T+1000,120_000,lambda _:('RETRY',3)),'RETRY')
        self.assertEqual(m.deliver(self.state,item,T+2000,120_000,lambda _:self.fail()),'SKIP')
        self.assertEqual(m.deliver(self.state,item,T+4000,120_000,lambda _:('SENT',2)),'SENT')
    def test_read_only_and_incomplete(self):
        self.bars(bar(1));
        with sqlite3.connect(self.reg) as c:c.execute("UPDATE events SET state='INCOMPLETE'")
        before=self.reg.read_bytes();self.assertEqual([x[1] for x in self.get()],['FORMATION']);self.assertEqual(before,self.reg.read_bytes())
    def test_crash_claim_not_resent(self):
        item=self.get()[0]
        with self.assertRaises(RuntimeError):m.deliver(self.state,item,T+1000,120_000,lambda _:(_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(m.deliver(self.state,item,T+2000,120_000,lambda _:self.fail()),'SKIP')
    def test_private_config(self):
        p=Path(self.temp.name)/'conf';p.write_text(json.dumps(dict(token='123:abc',chat_id='-123')));p.chmod(0o600)
        self.assertEqual(m.load_config(p)[2],('FORMATION','CONFIRM_1'))
        p.chmod(0o644)
        with self.assertRaises(ValueError):m.load_config(p)

if __name__=='__main__':unittest.main()

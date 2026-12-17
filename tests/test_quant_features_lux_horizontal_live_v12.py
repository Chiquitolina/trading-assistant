import argparse
import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from engine.live.data import quant_features_lux_horizontal_live_v12 as v
from engine.live.data import quant_features_lux_horizontal_live_v12_query as q

M=v.MIN
T=300*1_800_000
S='BTCUSDT'


def tr(a,t,price=100,qty=1,side='BUY',s=S):
    return v.Trade(s,a,t,float(price),float(qty),side)


def payload(a=1,t=T,p='100',qty='2',maker=False,st=1):
    return dict(e='aggTrade',s=S,a=a,T=t,p=p,q=qty,m=maker,st=st)


def row(s,d,state='CONTACTO_NUEVO',t=T+10000):
    return dict(symbol=s,source='V2',structure_ms=T,quote_ms=t,distance_pct=d,state=state)


def snap(rows,t=T+10000):
    return dict(version='UQ_LUX_HORIZONTAL_LIVE_V11',source_ok=True,created_ms=t,rows=rows,events=[])


class Tests(unittest.TestCase):
    def test_parse_side_and_contract(self):
        r=v.parse_trade({'stream':'btcusdt@aggTrade','data':payload()})
        self.assertEqual((r.side,r.quote,r.aid),('BUY',200,1))
        self.assertEqual(v.parse_trade(payload(maker=True)).side,'SELL')
        self.assertIsNone(v.parse_trade(payload(st=2)))
        self.assertIsNone(v.parse_trade(payload(p='nan')))
        self.assertIsNone(v.parse_trade(payload(maker='true')))
        x=payload();x.pop('st');self.assertEqual(v.parse_trade(x).symbol,S)
        self.assertIsNone(v.parse_trade({'result':None,'id':1}))

    def test_dynamic_priority_limit_and_manual(self):
        w=v.Watchlist(['BTCUSDT','ETHUSDT'],4)
        t=T+10000;m=snap([row('AAAUSDT',.05,'CONTACTO_PERSISTENTE'),row('BBBUSDT',.2),row('CCCUSDT',.3),row('DDDUSDT',1.1)],t)
        rank,why,_,fresh=w.choose(m,t)
        self.assertTrue(fresh);self.assertEqual(rank,['BTCUSDT','ETHUSDT','BBBUSDT','CCCUSDT'])
        rank,why,_,_=w.choose(m,t+1000,dict(symbol='ZZZUSDT',created_ms=t,until_ms=t+30*M))
        self.assertEqual(len(rank),4);self.assertEqual(why['ZZZUSDT'],'MANUAL')
        self.assertEqual(rank[:3],['BTCUSDT','ETHUSDT','ZZZUSDT'])
        self.assertFalse(v.candidates(m,t+50000,1.)[1])

    def test_store_notional_dedup_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'flow.sqlite3'
            st=v.Store(p)
            st.add(tr(1,T+100,100,2));st.flush()
            self.assertFalse(st.add(tr(1,T+100,100,2)))
            st.add(tr(2,T+200,100,3));st.add(tr(3,T+300,100,4,'SELL'))
            st.flush()
            rows=st.db.execute('SELECT side,quote,n,max_agg_quote FROM bubbles ORDER BY side').fetchall()
            self.assertEqual(rows,[('BUY',500.,2,300.),('SELL',400.,1,400.)])
            self.assertEqual(st.db.execute('SELECT buy,sell,n FROM minute').fetchone(),(500.,400.,3))
            st.close_all('TEST');st.db.close()
            st=v.Store(p)
            self.assertFalse(st.add(tr(3,T+300,100,4,'SELL')))
            st.add(tr(4,T+400,101,1));st.flush()
            self.assertEqual(st.db.execute('SELECT SUM(quote),SUM(n) FROM bubbles').fetchone(),(1001.,4))
            self.assertEqual(st.db.execute('SELECT COUNT(*) FROM segments').fetchone()[0],2)
            st.close_all('TEST');st.db.close()

    def test_gap_and_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=v.Store(Path(tmp)/'x.sqlite3')
            st.add(tr(1,T+100));st.add(tr(3,T+200))
            self.assertEqual(st.counters['suspected_gap'],1)
            st.close_all('DESCONECTADO')
            st.add(tr(10,T+1000));st.flush()
            self.assertEqual(st.counters['suspected_gap'],1)
            self.assertEqual(st.db.execute('SELECT COUNT(*) FROM segments').fetchone()[0],3)
            self.assertEqual(st.db.execute("SELECT COUNT(*) FROM segments WHERE end_reason='SALTO_ID'").fetchone()[0],1)
            self.assertFalse(st.add(tr(11,T+200),now=T+100000))
            st.close_all('TEST');st.db.close()

    def test_ohlc_order_and_bubble_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=v.Store(Path(tmp)/'x.sqlite3')
            st.add(tr(1,T,100));st.add(tr(2,T+200,101));st.flush()
            st.add(tr(3,T+300,99,2,'SELL'));st.add(tr(4,T+400,102));st.flush()
            st.add(tr(5,T+M+1,103));st.flush()
            self.assertEqual(st.db.execute('SELECT open,high,low,close FROM minute WHERE minute_ms=?',(T,)).fetchone(),(100.,102.,99.,102.))
            b=q.bubbles(st.db,S,T,T+5000,5,5,0)
            self.assertEqual(int(b.n.sum()),4)
            self.assertAlmostEqual(float(b.quote.sum()),501.)
            self.assertTrue((b.price>=b.low).all() and (b.price<=b.high).all())
            filtered=q.bubbles(st.db,S,T,T+5000,5,5,200)
            self.assertTrue((filtered.quote>=200).all())
            sales=q.bubbles(st.db,S,T,T+5000,5,5,0,1,('SELL',))
            self.assertEqual(sales.side.tolist(),['SELL'])
            self.assertAlmostEqual(float(sales.quote.sum()),198.)
            m=q.minutes(st.db,S,T,T+M+1000)
            self.assertEqual(len(m),1);self.assertTrue(m.complete.iloc[0])
            self.assertEqual(m.delta.iloc[0],105.)
            self.assertEqual(q.summary(m,T,T+M+1000)['complete_minutes'],1)
            # First partial bucket/minute at anchor is not falsely included.
            self.assertTrue(q.bubbles(st.db,S,T+1,T+5000,5,5).empty)
            self.assertTrue(q.minutes(st.db,S,T+1,T+M).empty)
            st.close_all('TEST');st.db.close()

    def test_relative_volume_and_cvd_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=v.Store(Path(tmp)/'x.sqlite3')
            for i in range(22):st.add(tr(i,T+i*M,100,qty=5 if i==20 else 1))
            st.close_all('DESELECTED')
            st.add(tr(23,T+24*M,100,qty=2));st.add(tr(24,T+25*M,100,qty=2));st.flush()
            m=q.minutes(st.db,S,T,T+21*M)
            z=q.summary(m,T,T+21*M)
            self.assertEqual(z['complete_minutes'],21)
            self.assertAlmostEqual(z['relative'],5.)
            m=q.minutes(st.db,S,T,T+25*M)
            self.assertEqual(m.iloc[-1].cvd,200.)
            self.assertEqual(m.iloc[-1].segment,m.segment.unique()[-1])
            st.close_all('TEST');st.db.close()

    def test_event_link_retention_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'x.sqlite3';st=v.Store(path)
            st.add(tr(1,T));st.flush()
            s={'events':[dict(id='a',symbol=S,kind='CONTACTO_NUEVO',observed_ms=T,payload={'zone_id':'z','low':99.,'high':100.})]}
            st.link_events(s,T,60*M);st.link_events(s,T,60*M)
            self.assertEqual(len(q.event_refs(st.db,S)),1)
            ro=q.connect_read(path)
            with self.assertRaises(Exception):ro.execute('DELETE FROM bubbles')
            ro.close()
            st.close_all('TEST')
            st.prune(T+120*M,60*M,64*1024**2)
            self.assertEqual(st.storage_range(),(None,None));self.assertTrue(q.event_refs(st.db,S).empty)
            st.db.close()

    def test_subscription_ack_and_unsubscribe(self):
        class Fake:
            async def send(self,s):self.message=json.loads(s)
        async def go():
            with tempfile.TemporaryDirectory() as tmp:
                a=argparse.Namespace(out=tmp,radar=tmp,pins=[S],max_symbols=2,distance=1.,retention_hours=6,max_db_mib=64,min_free_gib=.25)
                c=v.Collector(a);c.desired=[S];ws=Fake()
                await c.control(ws)
                self.assertEqual(ws.message['params'],['btcusdt@aggTrade']);self.assertFalse(c.active)
                c.handle(dict(id=ws.message['id'],result=None));self.assertEqual(c.active,{S})
                c.handle(payload(a=1,t=v.now_ms()));c.store.flush()
                self.assertEqual(c.store.counters['accepted'],1)
                c.desired=[];c.last_control=0
                await c.control(ws);self.assertEqual(ws.message['method'],'UNSUBSCRIBE')
                c.handle(dict(id=ws.message['id'],result=None));self.assertFalse(c.active)
                c.store.flush();self.assertEqual(c.store.db.execute('SELECT end_reason FROM segments').fetchone()[0],'DESELECTED')
                c.store.db.close();c.lock.close()
        asyncio.run(go())


if __name__=='__main__':unittest.main()

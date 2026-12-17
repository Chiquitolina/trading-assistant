import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_horizontal_live_v1 as live
from engine.live.data import quant_features_lux_horizontal_live_v11 as v
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v33 as v33

S=v.STEP


def level(mid,lo,hi,first=10*S):
    return dict(memory_id=mid,low=lo,high=hi,center=(lo+hi)/2,first_seen_ms=first,last_seen_ms=first,
                families=['TEST'],anchors=[first])


def candles(n=100):
    rng=np.random.default_rng(15);p=100+np.sin(np.arange(n)/3)*1.7+rng.normal(0,.15,n)
    return pd.DataFrame(dict(close_ms=S*np.arange(1,n+1),open=p,high=p+.2,low=p-.2,close=p,
                             volume=1.,quote_volume=np.where(np.arange(n)%10==0,1000.,100.)))


def fake_state(cut,levels,cl=99):
    b=[[t,cl,cl+.2,cl-.2,cl,1,100] for t in range(cut-55*S,cut+1,S)]
    return dict(symbol='XUSDT',last_ms=cut,segment_ms=cut-55*S,bars=b,maps={'V2':levels})


class Tests(unittest.TestCase):
    def test_group_intersection_no_chain_and_no_mutation(self):
        levels=[level('a',100,100.3),level('b',100.2,100.5),level('c',100.4,100.7)]
        before=json.dumps(levels)
        g=v.groups(levels)
        self.assertEqual(len(g),2)
        self.assertEqual(g[0]['members_n'],2)
        self.assertEqual(g[0]['anchors'],1)
        self.assertEqual(json.dumps(levels),before)
        self.assertEqual(v.groups(list(reversed(levels)))[0]['zone_id'],g[0]['zone_id'])

    def test_no_false_initial_gap_or_repeat(self):
        g=v.groups([level('a',100,100.3)])[0]
        a,l,e=v.observe(None,100_000,100.1,g)
        self.assertEqual(l,'CONTACTO_INICIAL');self.assertIsNone(e)
        a,l,e=v.observe(a,100_000,100.1,g)
        self.assertEqual(l,'CONTACTO_INICIAL');self.assertIsNone(e)
        a,l,e=v.observe(a,110_000,100.2,g)
        self.assertEqual(l,'CONTACTO_PERSISTENTE');self.assertIsNone(e)
        a,l,e=v.observe(a,200_000,100.1,g)
        self.assertEqual(l,'CONTACTO_INICIAL');self.assertIsNone(e)

    def test_approach_contact_reject_and_jump(self):
        g=v.groups([level('a',100,100.3)])[0]
        a,_,_=v.observe(None,100_000,99,g)
        a,l,e=v.observe(a,110_000,99.8,g);self.assertEqual(e,'APROXIMACION_NUEVA')
        a,l,e=v.observe(a,120_000,100.2,g);self.assertEqual(e,'CONTACTO_NUEVO')
        a,l,e=v.observe(a,130_000,100.1,g);self.assertIsNone(e)
        a,l,e=v.observe(a,140_000,99.8,g);self.assertEqual(e,'RECHAZO_MUESTREADO')
        a,l,e=v.observe(a,150_000,101,g);self.assertEqual(e,'CRUCE_MUESTREADO')

    def test_close_retest_and_failure(self):
        g=v.groups([level('a',100,100.3)])[0]
        l,ep=v.closed_transition({'close':99.8,'break':None},g,dict(t=S,close=101,high=102,low=99.8))
        self.assertEqual(l,'RUPTURA_CONFIRMADA_UP')
        l,ep=v.closed_transition({'close':101,'break':ep},g,dict(t=2*S,close=101.1,high=102,low=100.2))
        self.assertEqual(l,'RETEST_CONFIRMADO')
        l,ep=v.closed_transition({'close':101.1,'break':ep},g,dict(t=3*S,close=99.8,high=101.1,low=99.5))
        self.assertEqual(l,'FALSA_RUPTURA_CONFIRMADA');self.assertIsNone(ep)

    def test_touch_excludes_discovery_and_capped_history(self):
        b=pd.DataFrame(dict(close_ms=[S,2*S,3*S,4*S,5*S],low=[99,100,100,98,100],high=[101,100.2,100.2,99,101],close=[100,100.1,100.1,98.5,100.1]))
        g=v.groups([level('a',100,100.3,first=S)])[0]
        q=v.zone_quality(b,g)
        self.assertEqual(q['touches'],2)
        self.assertEqual(q['last_touch_ms'],5*S)
        q=v.zone_quality(b.iloc[2:],g)
        self.assertFalse(q['quality_complete']);self.assertEqual(q['touches'],1)

    def test_room_and_pre(self):
        g=v.groups([level('a',98,98.1),level('b',100,100.3),level('c',102,102.1)])
        room=v.room(100.2,g[1],g)
        self.assertAlmostEqual(room['room_up'],100*(102/100.2-1))
        self.assertAlmostEqual(room['room_down'],100*(1-98.1/100.2))
        b=candles()
        out=v.pre_context(b)
        self.assertAlmostEqual(out['compression_2h'],v31.span(b.iloc[-4:])/v31.span(b.iloc[-8:-4]))
        self.assertIsNone(v.pre_context(b.iloc[:3])['compression_2h'])

    def test_actual_v3_v31_rule_parity(self):
        b=candles(110)
        d,a=v2.scan(b);ev,_,_=v3.study('XUSDT',b,d,a)
        self.assertGreater(len(ev),0)
        event=ev.iloc[-1];cut=int(event.signal_ms);i=int(b.index[b.close_ms==cut][0])
        old=live.advance(live.empty_state('XUSDT',['V2'],{},'test'),b.iloc[:i])
        new=live.advance(old,b.iloc[i:i+1])
        r=v.frozen_activation('XUSDT',old,new,breadth=60)
        self.assertEqual(r['focus_id'],event.focus_id)
        expected=v31.pre_features(b.iloc[:i],event)
        for k in ('behavior','base_hours_3pct','range_ratio_2h','atr_ratio_6h'):
            if isinstance(expected[k],str):self.assertEqual(r['features'][k],expected[k])
            else:self.assertAlmostEqual(r['features'][k],expected[k])
        combined=pd.DataFrame([dict(event.to_dict(),**expected)])
        for rule,subset in v33.cohorts(combined).items():
            self.assertEqual(r['raw_rules'][rule],bool(len(subset)),rule)
        self.assertIsNone(v.frozen_activation('XUSDT',new,old))

    def test_sampled_outcome_gap_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            j=v.Journal(Path(tmp)/'test.sqlite3')
            t=100*S
            eid=j.add('X','V2','CONTACTO_NUEVO',t,t,100,{},'a')
            self.assertEqual(eid,j.add('X','V2','CONTACTO_NUEVO',t,t,100,{},'a'))
            for i in range(1,16):j.update({'X':(t+i*v.MIN,100+i*.1)},t+i*v.MIN)
            o=j.db.execute('SELECT status,return_pct,mfe_up_pct,mae_up_pct FROM outcomes WHERE id=? AND horizon_min=15',(eid,)).fetchone()
            self.assertEqual(o[0],'OK_MUESTREADO');self.assertAlmostEqual(o[1],1.5);self.assertAlmostEqual(o[2],1.5);self.assertEqual(o[3],0.)
            j.update({'X':(t+30*v.MIN,105)},t+30*v.MIN)
            self.assertEqual(j.db.execute('SELECT status FROM outcomes WHERE horizon_min=30').fetchone()[0],'COBERTURA_INSUFICIENTE')
            self.assertEqual(j.stats()['events'],1)
            j.db.close()

    def test_parent_integration_and_stale_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'in';(src/'state').mkdir(parents=True)
            cut=100*S;g=level('a',100,100.3,first=60*S)
            live.writej(src/'state'/'XUSDT.json',fake_state(cut,[g]))
            e=v.Enricher(src,root/'out')
            def publish(t,p):
                m=dict(version=live.VERSION,created_ms=t,poll_seconds=10,requested=1,modes=['V2'],
                       rows=[dict(symbol='XUSDT',quote_ms=t,price=p,structure_ms=cut)],statuses=[])
                live.writej(src/'snapshot.json',m);return e.current(t)
            x=publish(cut+10000,99.0);self.assertEqual(x['covered'],1);self.assertEqual(x['stats']['events'],0)
            x=publish(cut+20000,99.8);self.assertEqual(x['stats']['events'],1)
            x=publish(cut+30000,100.1);self.assertEqual(x['rows'][0]['state'],'CONTACTO_NUEVO');self.assertEqual(x['stats']['events'],2)
            self.assertEqual(e.current(cut+31000)['stats']['events'],2)
            stale=e.current(cut+120000);self.assertFalse(stale['source_ok']);self.assertEqual(stale['rows'],[])
            e.j.db.close();e.lock.close()


if __name__=='__main__':unittest.main()

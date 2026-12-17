import json
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_live_v1 as live


def bars(n=100):
    rng=np.random.default_rng(4)
    p=100+np.sin(np.arange(n)/3)*1.2+rng.normal(0,.12,n)
    t=1_800_000*np.arange(1,n+1)
    return pd.DataFrame(dict(close_ms=t,open=p,high=p+.2,low=p-.2,close=p,volume=1.,quote_volume=100.))


def parity(f,z):
    d,_=v2.scan(f)
    ref=v2.memory_at(d,f,int(f.close_ms.iloc[-1]))
    actual={r['memory_id']:r for r in z['maps']['V2']}
    assert set(actual)==set(ref.memory_id)
    for r in ref.itertuples():
        a=actual[r.memory_id]
        assert (a['center'],a['low'],a['high'],a['first_seen_ms'],a['last_seen_ms'])==(r.center,r.low,r.high,r.first_seen_ms,r.last_seen_ms)
        assert '|'.join(a['families'])==r.families
        assert len(a['anchors'])==r.anchors


class TestRadar(unittest.TestCase):
    def test_v2_memory_parity_split_resume(self):
        f=bars(355)
        z=live.empty_state('BTCUSDT',['V2'],{},'test')
        a=live.advance(z,f.iloc[:341])
        a=json.loads(json.dumps(a))
        b=live.advance(a,f.iloc[341:])
        parity(f,b)
        self.assertEqual(b,live.advance(z,f))
        self.assertEqual(len(b['bars']),336)

    def test_gap_parity(self):
        f=bars(75)
        f.loc[30:,'close_ms']+=v1.STEP
        z=live.advance(live.empty_state('XUSDT',['V2'],{},'test'),f[:30])
        z=live.advance(z,f[30:])
        parity(f,z)
        self.assertEqual(z['segment_ms'],int(f.close_ms.iloc[30]))
        self.assertEqual(len(z['bars']),45)

    def test_ttl_expiry_even_without_new_discovery(self):
        f=bars(340)
        t=int(f.close_ms.iloc[0])
        a=dict(center=100.,low=99.,high=101.,family='TEST',known_ms=t,anchor_times=json.dumps([t]))
        def snapshot(x):
            return [a] if len(x)==1 and int(x.close_ms.iloc[-1])==t else []
        with patch.object(v2,'snapshot',snapshot):
            z=live.advance(live.empty_state('XUSDT',['V2'],{},'test'),f.iloc[:337])
            self.assertEqual(len(z['maps']['V2']),1)  # exactly TTL
            z=live.advance(z,f.iloc[337:])
            self.assertFalse(z['maps']['V2'])

    def test_direction_and_nearest(self):
        z=live.empty_state('XUSDT',['V2'],{},'test')
        z['last_ms']=1
        def level(n,lo,hi):
            return dict(memory_id=str(n),center=(lo+hi)/2,low=lo,high=hi,first_seen_ms=0,
                        last_seen_ms=1,families=['TEST'],anchors=[0])
        z['maps']['V2']=[level(1,101,102),level(2,105,106),level(3,95,96),level(4,99.9,100.1)]
        r={r['side']:r for r in live.nearest(z,100,60_000,[(20_000,98)])}
        self.assertEqual(r['ARRIBA']['movement'],'ACERCÁNDOSE')
        self.assertEqual(r['ABAJO']['movement'],'ALEJÁNDOSE')
        self.assertEqual(r['EN_BANDA']['distance_pct'],0)
        self.assertEqual(r['ARRIBA']['memory_id'],'1')
        self.assertEqual(r['ARRIBA']['count_side'],2)
        self.assertAlmostEqual(r['ARRIBA']['distance_pct'],1)
        self.assertAlmostEqual(r['ABAJO']['distance_pct'],4)
        self.assertEqual(live.nearest(z,103,60_000,[(20_000,98)])[0]['source'],'V2')
        z['maps']['V2']=[level(1,101,102)]
        self.assertEqual(live.nearest(z,103,60_000,[(20_000,98)])[0]['movement'],'CAMBIO_DE_LADO')
        z['maps']['V2'][0]['first_seen_ms']=50_000
        self.assertEqual(live.nearest(z,103,60_000,[(20_000,98)])[0]['movement'],'SIN_HISTORIA')

    def test_never_rank_stale_ticker(self):
        api=live.PublicAPI()
        with patch.object(api,'get',return_value=[dict(symbol='XUSDT',price='10',time=1),
                   dict(symbol='YUSDT',price='20',time=100_000),dict(symbol='ZUSDT',price='nan',time=100_000)]):
            self.assertEqual(api.prices({'XUSDT','YUSDT','ZUSDT'},t=100_000),{'YUSDT':(100_000,20.)})

    def test_overlap_and_candle_cut(self):
        f=bars(30)
        a=live.advance(live.empty_state('XUSDT',['V2'],{},'test'),f)
        with self.assertRaises(ValueError):live.advance(a,f)
        self.assertEqual(live.closed_cut(10*v1.STEP+4999),9*v1.STEP)
        self.assertEqual(live.closed_cut(10*v1.STEP+5000),10*v1.STEP)

    def test_short_separate(self):
        z=live.advance(live.empty_state('XUSDT',['V2','SHORT_V1'],{},'test'),bars(55))
        self.assertEqual(set(z['maps']),{'V2','SHORT_V1'})
        self.assertTrue(any('RANGE_LOW_12H' in r['families'] for r in z['maps']['SHORT_V1']))
        self.assertFalse(any('RANGE_LOW_12H' in r['families'] for r in z['maps']['V2']))


if __name__=='__main__':unittest.main()

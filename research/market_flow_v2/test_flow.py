import json
import unittest
from unittest.mock import patch
import pandas as pd
import numpy as np
from .features import build
from .study import study
from .oi import enrich
from .live import _aggregate
from .diagnostics import diagnostics
from tempfile import TemporaryDirectory
from pathlib import Path


def bars(n=2140):
    rng=np.random.default_rng(161)
    ts=pd.date_range("2026-01-01",periods=n,freq="5min",tz="UTC")
    data=[]
    for s in ['BTCUSDT','AUSDT','ZUSDT']:
        c=100+rng.random(n)
        q=100+rng.random(n)*5
        data.append(pd.DataFrame(dict(ts=ts,symbol=s,open=c,high=c+1,low=c-1,close=c,
                                      buy=q*.55,quote=q,trades=2,oi=c)))
    return pd.concat(data,ignore_index=True)


class TestFlow(unittest.TestCase):
    def test_prefix(self):
        x=bars()
        cut=x.ts.max()-pd.Timedelta(hours=3)
        a=build(x[x.ts<=cut])
        b=build(x)
        pd.testing.assert_frame_equal(a,b[b.ts<=cut].reset_index(drop=True),check_categorical=False)

    def test_baseline(self):
        p=build(bars())
        one=p[p.symbol=='BTCUSDT']
        expected=one.quote.iloc[-2064:-48].to_numpy().reshape(42,48).sum(axis=1)
        self.assertAlmostEqual(one.rvol_4h.iloc[-1],one.quote.tail(48).sum()/np.median(expected))
        self.assertTrue(one.rvol_4h.iloc[:2063].isna().all())
        self.assertAlmostEqual(one.delta_pct.iloc[-1],10)
        self.assertAlmostEqual(p[p.ts==p.ts.max()].share_pct.sum(),100)

    def test_gap(self):
        x=bars(130)
        x=x.drop(100)
        p=build(x)
        self.assertTrue(p[p.symbol=='BTCUSDT'].rank_flow.tail(29).isna().all())

    def test_duplicate(self):
        x=bars(100)
        with self.assertRaises(ValueError):
            build(pd.concat([x,x.iloc[:1]]))

    def test_bad_volume(self):
        x=bars(100)
        x.loc[0,'buy']=999
        with self.assertRaises(ValueError):
            build(x)

    def test_coverage(self):
        self.assertTrue(build(bars(100),4).rank_flow.isna().all())

    def test_no_inference(self):
        p=build(bars(120).drop(columns=['buy','oi','trades']))
        self.assertTrue(p[['delta_pct','oi_change','trades_1h']].isna().all().all())

    def test_available(self):
        t=pd.Timestamp('2026-01-01 12:00',tz='UTC')
        data=pd.DataFrame(dict(ts=[t,t+pd.Timedelta(minutes=5),t+pd.Timedelta(minutes=20)],symbol='AAAUSDT'))
        with TemporaryDirectory() as d, patch('research.market_flow_v2.oi._daily',
              return_value=pd.DataFrame(dict(available=[data.ts[1]],oi=[32]))):
            f=enrich(data,d)
            self.assertTrue(pd.isna(f.oi[0]) and f.oi[1]==32 and pd.isna(f.oi[2]))

    def test_flat(self):
        x=bars(300)
        x[['open','close']]=101
        r=study(build(x))
        self.assertTrue((r.net_bps.dropna()==-12).all())
        self.assertTrue((r.stress_bps.dropna()==-16).all())

    def test_missing_minute(self):
        x=bars(5).iloc[:5].copy()
        x.ts=pd.date_range('2026-01-01',periods=5,freq='min',tz='UTC')
        self.assertEqual(len(_aggregate(x,1,x.ts.min(),x.ts.max()+pd.Timedelta(minutes=1))),1)
        self.assertTrue(_aggregate(x.iloc[:-1],1,x.ts.min(),x.ts.max()+pd.Timedelta(minutes=1)).empty)

    def test_v1_reference(self):
        from engine.live.data.market_flow_analyzer import MarketFlowAnalyzer
        a=bars()
        p=build(a)
        b=a[a.symbol=='BTCUSDT'].tail(43*12)
        series=[]
        for i in range(43):
            z=b.iloc[i*12:i*12+12]
            series.append(json.dumps(dict(timestamp=i*3600000,close=float(z.close.iloc[-1]),
                                          quoteVolume=float(z.quote.sum()))))
        data,error=MarketFlowAnalyzer(None)._calculate_symbol_metrics('BTCUSDT',series,42*3600000,'1h')
        self.assertIsNone(error)
        last=p[p.symbol=='BTCUSDT'].iloc[-1]
        self.assertAlmostEqual(data['relative_volume_1h'],last.rvol_1h,places=4)
        self.assertAlmostEqual(data['return_pct_1h'],last.ret_1h,places=4)

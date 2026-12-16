import hashlib,io,json,math,tempfile,time,unittest,zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF,MIN,WEEK_ORIGIN
from engine.live.data.market_intelligence_live_v11 import boundary
from engine.live.data.market_intelligence_v12 import Context
from engine.live.data.market_flow_v13 import parse_rows,aggregate,features,summarize,cvd
from engine.live.data.regime_intelligence_v13 import frame,evaluate,lifecycle,historical_rows
from engine.live.data.market_intelligence_live_v13 import Store,batch,universe
from engine.live.data.market_flow_history_v13 import read_archive,load_symbol,build

T=1800000000000

def kline(close,step,q=100,b=70,price=100):return [close-step,price,price+1,price-1,price+.1,10,close-1,q,11,5,b,0]
def sample(tf,sign=-1):
    t=boundary(T,tf);step=TF[tf]*MIN
    prices=100*np.exp(np.cumsum([sign*.002*(1+(i%3)*.3) for i in range(24)]));bs=[30 if sign<0 else 70]*24
    return {'close_ms':t,'series':[dict(close_ms=t-(23-i)*step,btc_price=float(p),breadth=b) for i,(p,b) in enumerate(zip(prices,bs))],'breadth':bs[-1],'coverage_pct':99,'median_relative_volume':1.4,'median_return_pct':sign*.5}

class TestV13(unittest.TestCase):
    def test_flow_math_no_price_proxy(self):
        d=parse_rows([kline(T,5*MIN,100,70)],5,T);f=features(d).iloc[0];self.assertAlmostEqual(f.delta,40);self.assertAlmostEqual(f.pressure,40);self.assertTrue(f.absorption_proxy)
        e=parse_rows([kline(T,5*MIN,300,100)],5,T);r=summarize([('BTCUSDT',d),('ETHUSDT',e)],['BTCUSDT','ETHUSDT'],pd.Index([T])).iloc[0]
        self.assertEqual(r.buy_quote,170);self.assertEqual(r.sell_quote,230);self.assertEqual(r.delta_quote,-60);self.assertAlmostEqual(r.pressure_pct,-15);self.assertAlmostEqual(r.equal_pressure_pct,(40-100/3)/2);self.assertAlmostEqual(r.ex_btc_pressure_pct,-100/3);self.assertEqual(r.sell_participation_pct,50)
    def test_future_missing_invalid_conflict(self):
        rows=[kline(T,5*MIN),kline(T+5*MIN,5*MIN),kline(T-5*MIN,5*MIN,100,101)]
        self.assertEqual(list(parse_rows(rows,5,T).index),[T]);self.assertTrue(parse_rows(rows+[kline(T,5*MIN,100,60)],5,T).empty)
        d=parse_rows([kline(T,5*MIN)],5,T);r=summarize([('BTCUSDT',d)],['BTCUSDT','ETHUSDT'],pd.Index([T])).iloc[0];self.assertEqual(r.coverage_pct,50);self.assertTrue(math.isnan(r.pressure_pct));self.assertEqual(r.btc_pressure_pct,40)
    def test_aggregate_gap_week(self):
        t=boundary(T,'1h');d=parse_rows([kline(t-i*5*MIN,5*MIN) for i in range(12)],5,t);a=aggregate(d,'1h',5);self.assertEqual(a.iloc[0].taker_quote,840);self.assertTrue(aggregate(d.drop(d.index[3]),'1h',5).empty)
        w=boundary(T,'7D');d=parse_rows([kline(w-i*1440*MIN,1440*MIN) for i in range(7)],1440,w);self.assertEqual(list(aggregate(d,'7D',1440).index),[w]);self.assertEqual(aggregate(d,'7D',1440).iloc[0].quote_volume,700)
    def test_cvd_cohort_gap(self):
        a=[(T,dict(delta_quote=3,cohort='a')),(T+MIN,dict(delta_quote=5,cohort='a')),(T+2*MIN,dict(delta_quote=2,cohort='b')),(T+4*MIN,dict(delta_quote=4,cohort='b')),(T+5*MIN,dict(delta_quote=None,cohort='b'))]
        self.assertEqual([x[0] for x in cvd(a,MIN)],[3,8,2,4,None])
    def test_regime_causal_trend(self):
        rows={k:sample(k) for k in TF};r=evaluate(rows);self.assertEqual(r['global']['state'],'BEARISH');self.assertEqual(r['global']['alignment'],-100)
        x=rows['1h'];a=frame(x,'1h');x['series'].append(dict(close_ms=x['close_ms']+60*MIN,btc_price=999999,breadth=100));self.assertEqual(a,frame(x,'1h'));x['series'].pop(3);self.assertFalse(frame(x,'1h')['valid']);self.assertEqual(evaluate(rows)['global']['state'],'N/D')
    def test_regime_requires_collective(self):
        x=sample('1h');x['coverage_pct']=94;self.assertFalse(frame(x,'1h')['valid']);self.assertIsNotNone(frame(x,'1h')['trend_strength']);x['coverage_pct']=99;x['breadth']=None;self.assertFalse(frame(x,'1h')['valid'])
    def test_lifecycle(self):
        a=evaluate({k:sample(k) for k in TF});b=evaluate({k:sample(k,1) for k in TF});n=evaluate({});out=lifecycle([(T,a),(T+5*MIN,a),(T+10*MIN,b),(T+15*MIN,n),(T+20*MIN,b),(T+30*MIN,b)]);self.assertEqual([x['persistence_min'] for x in out],[0,5,0,None,0,0]);self.assertIsNotNone(out[2]['transition']);self.assertIsNone(out[-1]['transition'])
    def test_batch_and_store(self):
        class Fake:
            def fetch(self,s,tf,t,limit):return parse_rows([kline(t-i*5*MIN,5*MIN,b=60 if s=='BTCUSDT' else 40) for i in range(limit)],5,t),None
        targets={k:boundary(T,k) for k in ('5m','15m','30m','1h','4h')};out=batch(Fake(),['BTCUSDT','ETHUSDT'],'5m',targets,2,95,True)
        for k,r in out.items():self.assertEqual(r['coverage_pct'],100);self.assertEqual(r['pressure_pct'],0);self.assertEqual(len(r['assets']),2)
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'x.db');store.flow('5m',T,out['5m']);r=store.latest('5m',T);self.assertNotIn('assets',r);self.assertIsNone(store.latest('5m',T+5*MIN));self.assertEqual(json.loads(store.db.execute('select payload from flow_assets').fetchone()[0])['BTCUSDT']['pressure'],20);store.regime(T,evaluate({}));store.regime(T,evaluate({k:sample(k) for k in TF}));self.assertEqual(json.loads(store.db.execute('select payload from regime').fetchone()[0])['global']['state'],'N/D');store.db.close()
    def test_archive_cache_checksum_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);s='BTCUSDT';(root/s).mkdir();start=int(pd.Timestamp('2026-09-01',tz='UTC').timestamp()*1000);end=start+1440*MIN
            manifests=[]
            for interval,m in [('5m',5),('1d',1440)]:
                rows=[kline(start+(i+1)*m*MIN,m*MIN) for i in range(1440//m)];b=io.BytesIO()
                with zipfile.ZipFile(b,'w') as z:z.writestr('x.csv','\n'.join(','.join(map(str,r)) for r in rows))
                raw=b.getvalue();sha=hashlib.sha256(raw).hexdigest();p=root/s/f'{s}-{interval}-2026-09-01.zip';p.write_bytes(raw);p.with_suffix('.zip.CHECKSUM').write_text(sha+' x.zip');r=dict(symbol=s,files=[dict(period='2026-09-01',sha256=sha,rows=len(rows))],errors=[]);mp=root/f'{interval}.json';mp.write_text(json.dumps(dict(interval=interval,start='2026-09-01',end_exclusive='2026-09-02',symbols=[r])));manifests.append(mp);self.assertEqual(len(load_symbol(root,r,interval)[0]),len(rows))
            meta=build(root,*manifests,[s],root/'out',start,end,True);self.assertEqual(meta['valid_rows']['5m'],288);self.assertEqual(meta['valid_rows']['1D'],1);self.assertEqual(meta['valid_rows']['7D'],0)
            p.write_bytes(b'corrupt');d,errors=load_symbol(root,r,interval);self.assertTrue(d.empty);self.assertTrue(errors)
    def test_unicode_universe(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'u';p.write_text('ETHUSDT\n币安人生USDT\nBTCUSDT');self.assertEqual(len(universe(p)),3);self.assertEqual(universe(p,1),['BTCUSDT'])

import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v32 as w

class Wide(unittest.TestCase):
    def test_universe(self):
        self.assertEqual(w.universe(None,'BTCUSDT,ETHUSDT'),['BTCUSDT','ETHUSDT'])
        with self.assertRaises(ValueError):w.universe(None,'BTCUSDT,BTCUSDT')
    def test_unicode_universe_file(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'symbols.txt';p.write_text('BTCUSDT\n币安人生USDT\n我踏马来了USDT\n',encoding='utf-8')
            self.assertEqual(w.universe(p),['BTCUSDT','币安人生USDT','我踏马来了USDT'])
            self.assertEqual(w.universe(None,'我踏马来了USDT,币安人生USDT'),['币安人生USDT','我踏马来了USDT'])
    def test_universe_rejects_unsafe_symbols(self):
        for bad in ('../BTCUSDT','A/BUSDT','A\\BUSDT','BTC USDT','BTCUSDC','USDT','BTCUSDT,btcUSDT','A?USDT'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):w.universe(None,bad)
    def test_unicode_request_encoding(self):
        from urllib.parse import urlsplit,parse_qs
        from io import BytesIO
        import json
        for symbol in ('币安人生USDT','我踏马来了USDT'):
            row=[0,'1','2','1','2','3',w.v1.STEP-1,'6']
            with patch.object(w.v1,'urlopen',return_value=BytesIO(json.dumps([row]).encode())) as request,patch.object(w.v1.time,'sleep'):
                b=w.v1.download(symbol,0,w.v1.STEP)
                url=request.call_args.args[0].full_url
                self.assertTrue(url.isascii());self.assertEqual(parse_qs(urlsplit(url).query)['symbol'],[symbol]);self.assertEqual(len(b),1)
    def test_coverage(self):
        b=pd.DataFrame({'close_ms':[w.v1.STEP,2*w.v1.STEP,3*w.v1.STEP]})
        self.assertTrue(w.coverage(b,0,3*w.v1.STEP)['full'])
        self.assertFalse(w.coverage(b.iloc[[0,2]],0,3*w.v1.STEP)['full'])
    def test_global_matches_frozen(self):
        e=pd.DataFrame([dict(event_id='a',symbol='X',signal_ms=w.v1.STEP,episode_id='a',volume_ratio=5.,focus_age_hours=25.,range_6h_pct=2.,atr_ratio_6h=.5,volume_ratio_pre_6h=.5,behavior='RECLAIM'),dict(event_id='b',symbol='X',signal_ms=2*w.v1.STEP,episode_id='a',volume_ratio=5.,focus_age_hours=25.,range_6h_pct=2.,atr_ratio_6h=.5,volume_ratio_pre_6h=.5,behavior='RECLAIM')]);o=pd.DataFrame([dict(event_id=x,symbol='X',horizon_min=h,status='OK',net_pct=v) for x,v in [('a',1.),('b',2.)] for h in w.v3.HORIZONS]);s=w.v31.stats(e,o);g=w.global_stats(e,o,'ALL');k=g[(g.rule=='AGE24_BASE3')&(g.cooldown_min==120)&(g.horizon_min==120)].iloc[0];self.assertEqual(k.evaluable,1);self.assertEqual(k.mean_pct,1.);self.assertEqual(k.mean_pct,s[(s.scope=='ALL')&(s.rule=='AGE24_BASE3')&(s.cooldown_min==120)&(s.horizon_min==120)].mean_pct.iloc[0]);self.assertEqual(len(g),360)
    def test_empty_population(self):
        e=pd.DataFrame(columns=w.NARROW);o=pd.DataFrame(columns=w.POST);g=w.global_stats(e,o,'EMPTY');self.assertEqual(len(g),360);self.assertEqual(g.evaluable.sum(),0)
    def test_window_cut(self):
        b=pd.DataFrame({'close_ms':[1,2,3]});e=pd.DataFrame({'event_id':['a','b','c'],'signal_ms':[1,2,3]});j=pd.DataFrame({'event_id':['a','b','c']});o=pd.DataFrame([{'event_id':x,'horizon_min':h} for x in ['a','b','c'] for h in w.v3.HORIZONS]);a=pd.DataFrame({'signal_ms':[1,2,3]})
        with patch.object(w.v2,'scan',return_value=(None,a)),patch.object(w.v3,'study',return_value=(e,j,o)),patch.object(w.v31,'enrich',return_value=e):
            q,k,z=w.replay('X',b,2,3);self.assertEqual(q.event_id.tolist(),['b']);self.assertEqual(k.event_id.tolist(),['b']);self.assertEqual(len(z),8)
    def test_resume_coverage_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);plan=dict(start_ms=0,end_ms=w.DAY,warmup_days=14,input_dir=None)
            with patch.object(w,'load_bars',return_value=pd.DataFrame(columns=w.v1.COLS)) as mock:
                a=w.shard('BTCUSDT',p,plan);b=w.shard('BTCUSDT',p,plan);self.assertEqual(a,b);self.assertEqual(mock.call_count,1);self.assertEqual(a['status'],'EXCLUDED_COVERAGE')
    def test_endpoint_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.object(w,'load_bars',side_effect=w.EndpointUnavailable('invalid')):
                r=w.shard('BTCUSDT',Path(td),dict(start_ms=0,end_ms=w.DAY,warmup_days=14,input_dir=None));self.assertEqual(r['status'],'EXCLUDED_ENDPOINT')
    def test_comparison_common_universe(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runs=[]
            for i,month in enumerate((9,10,11)):
                p=root/f'w{i}';p.mkdir();runs.append(str(p));start=w.v1.ms(f'2026-{month:02d}-01');syms=['BTCUSDT','DYMUSDT'] if i<2 else ['BTCUSDT'];e=pd.DataFrame([dict(event_id=s+str(i),symbol=s,signal_ms=start,episode_id=s+str(i),volume_ratio=5.,focus_age_hours=25.,range_6h_pct=2.,atr_ratio_6h=.5,volume_ratio_pre_6h=.5,behavior='RECLAIM') for s in syms]);o=pd.DataFrame([dict(event_id=x.event_id,symbol=x.symbol,horizon_min=h,status='OK',net_pct=1.) for x in e.itertuples() for h in w.v3.HORIZONS]);e.to_csv(p/'events.csv.gz',index=False);o.to_csv(p/'outcomes.csv.gz',index=False);w.global_stats(e,o,'ALL').to_csv(p/'validation.csv',index=False);pl=dict(start_ms=start,end_ms=start+15*w.DAY,symbols=['BTCUSDT','DYMUSDT'],warmup_days=14,parent_hashes={},runner_sha256='x',fee_bps=4,slip_bps=1);m=dict(runner_version=w.VERSION,phase='COMPLETE',plan=pl,symbols={s:{} for s in syms},hashes={n:w.hashfile(p/n) for n in ('events.csv.gz','outcomes.csv.gz','validation.csv')});w.write_json(p/'summary.json',m)
            w.compare(runs,root/'compare');q=pd.read_csv(root/'compare'/'comparison.csv');r=q[(q.population=='COMMON_UNSEEN')&(q.rule=='AGE24_BASE3')&(q.cooldown_min==120)&(q.horizon_min==120)].iloc[0];self.assertTrue(r.positive_all_windows);self.assertEqual(r.total_evaluable,3)
if __name__=='__main__':unittest.main()

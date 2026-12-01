import gzip
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import numpy as np
from engine.live.data import rsi_market_history_v351 as h
from engine.live.data.rsi_market_core import wilder


def row(ts,p=100): return [ts,p,p+1,p-1,p,2,ts+h.STEP-1,200]


def zipdata(rows):
    f=io.BytesIO()
    with zipfile.ZipFile(f,'w') as z:
        z.writestr('test.csv','open_time,open,high,low,close,volume,close_time,quote_volume\n'+'\n'.join(','.join(map(str,r)) for r in rows))
    return f.getvalue()


class MockClient:
    rest=True
    def __init__(self,missing): self.missing=missing;self.calls=[]
    def archive(self,s,kind,label):
        if kind=='monthly':return None
        t=h.date_ms(label)
        return zipdata([row(t+i*h.STEP,100+i%7) for i in range(1440) if t+i*h.STEP not in self.missing]),dict(source='ARCHIVE_SHA256')
    def klines(self,s,a,b):
        self.calls.append((a,b));return [row(t,100+(t//h.STEP)%7) for t in range(a,b,h.STEP)],dict(source='REST_TLS')


class HistoryTests(unittest.TestCase):
    def plan(self):return h.make_plan('2026-10-01','2026-10-02',['BTCUSDT'])
    def test_universe_and_plan(self):
        p=h.make_plan('2026-10-31','2026-11-30',['BTCUSDT','AUSDT','币安人生USDT']);self.assertEqual(p['minutes'],43200);self.assertEqual(len(p['symbols']),3)
        for syms in [['../BTCUSDT'],['BTCUSDT','BTCUSDT'],['BTCUSD']]:
            with self.assertRaises(ValueError):h.valid_symbols(syms)
        with self.assertRaises(ValueError):h.make_plan('2026-10-01','2026-12-01',['BTCUSDT'])
    def test_parse_and_conflict(self):
        g=np.full((2,7),np.nan);a=60_000
        self.assertEqual(h.insert_rows(g,[row(a),row(a)],a,a,a+2*h.STEP),1)
        with self.assertRaises(ValueError):h.insert_rows(g,[row(a,110)],a,a,a+2*h.STEP)
        for bad in [[a,100,90,99,100,1,a+h.STEP-1,1],row(a+1),[a,100,101,99,100,1,a+h.STEP,1]]:
            with self.assertRaises(ValueError):h.parse_row(bad)
    def test_rsi_warmup_gap_and_causal(self):
        g=np.full((1000,7),np.nan);g[:,3]=100+np.sin(np.arange(1000)/5);g[500,3]=np.nan
        h.reconstruct(g);self.assertTrue(np.isnan(g[:399,6]).all());self.assertAlmostEqual(g[400,6],wilder(g[:501,3].tolist()[:500],6)[400]);self.assertTrue(np.isnan(g[500:900,6]).all());self.assertTrue(np.isfinite(g[900,6]))
        old=g[:450,6].copy();g[450:500,3]+=50;h.reconstruct(g);np.testing.assert_equal(old,g[:450,6])
    def test_archive_sha_and_unicode(self):
        raw=zipdata([row(0)]);c=h.Client()
        with patch.object(c,'get',side_effect=[(h.sha(raw)+'  f.zip').encode(),raw]) as get:
            result=c.archive('币安人生USDT','daily','2026-10-01');self.assertEqual(result[0],raw);self.assertIn('%',get.call_args_list[0].args[0]);self.assertEqual(list(h.zip_rows(raw))[1][0],'0')
        with patch.object(c,'get',side_effect=[b'0'*64,raw]):
            with self.assertRaises(ValueError):c.archive('BTCUSDT','daily','2026-10-01')
    def test_checksum_utf8_filename_and_strict_digest(self):
        raw=zipdata([row(0)]);c=h.Client()
        for name in ('币安人生USDT','测试USDT'):
            check=(h.sha(raw).upper()+'  '+name+'-1m-2026-10.zip\n').encode('utf-8')
            with patch.object(c,'get',side_effect=[check,raw]):
                result=c.archive(name,'monthly','2026-10')
                self.assertEqual(result[0],raw)
                self.assertEqual(result[1]['sha256'],h.sha(raw))
        for bad in (b'',b'   ',b'g'*64,b'0'*63,b'0'*65,b'\xff'*64):
            with patch.object(c,'get',return_value=bad) as get:
                with self.assertRaisesRegex(ValueError,'CHECKSUM inválido'):
                    c.archive('BTCUSDT','monthly','2026-10')
                self.assertEqual(get.call_count,1)
        with patch.object(c,'get',side_effect=[('0'*64+'  币安人生USDT.zip').encode('utf-8'),raw]):
            with self.assertRaisesRegex(ValueError,'SHA256 remoto no coincide'):
                c.archive('币安人生USDT','monthly','2026-10')
    def test_daily_rest_and_gap_audit(self):
        p=self.plan();t=p['start_ms']+h.STEP;cl=MockClient({t});g,prov,absent=h.build_symbol(p,'BTCUSDT',cl)
        self.assertEqual(cl.calls,[(t,t+h.STEP)]);self.assertEqual(h.stats(p,g)['status'],'COMPLETE');self.assertEqual(len(prov),3)
        cl.rest=False;g,_,_=h.build_symbol(p,'BTCUSDT',cl);s=h.stats(p,g);self.assertEqual(s['missing'],1);self.assertEqual(s['rsi_valid'],1040);self.assertEqual(s['status'],'PARTIAL')
    def test_persistence_hash_and_frozen_plan(self):
        p=self.plan();g,prov,absent=h.build_symbol(p,'BTCUSDT',MockClient(set()))
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);h.prepare(d,p);self.assertEqual(h.audit(d,p)['not_built'],1);h.save_symbol(d,p,'BTCUSDT',g,prov,absent);self.assertEqual(h.audit(d,p)['complete'],1)
            np.testing.assert_equal(g,h.load_symbol(d,p,'BTCUSDT')[0]);
            with self.assertRaises(ValueError):h.prepare(d,{**p,'period':9})
            with (d/'BTCUSDT.npz').open('ab') as f:f.write(b'bad')
            self.assertEqual(h.audit(d,p)['corrupt'],1)
    def test_snapshot_parity_close_time(self):
        p=self.plan();g,pr,ab=h.build_symbol(p,'BTCUSDT',MockClient(set()))
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);h.prepare(d,p);h.save_symbol(d,p,'BTCUSDT',g,pr,ab);db=d/'v1.sqlite3';ts=p['start_ms']+h.STEP;x=g[1440]
            with sqlite3.connect(db) as c:
                c.execute('CREATE TABLE snapshots(tf TEXT,close_ms INTEGER,payload BLOB)');s=dict(version=1,tf='1m',close_ms=ts,received=1,rows=[dict(symbol='BTCUSDT',price=float(x[3]),rsi_6=float(x[6]))]);c.execute('INSERT INTO snapshots VALUES (?,?,?)',('1m',ts,gzip.compress(json.dumps(s).encode())))
            self.assertEqual(h.compare_archive(d,p,db),dict(matched=1,price_mismatch=0,rsi_gt_001=0))

if __name__=='__main__':unittest.main()

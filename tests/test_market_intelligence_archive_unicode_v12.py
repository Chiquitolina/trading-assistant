import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from engine.live.data import market_intelligence_archive_v12 as a

class ArchiveUnicodeTests(unittest.TestCase):
    def test_actual_universe_symbols(self):
        for s in ('BTCUSDT','1000PEPEUSDT','币安人生USDT','我踏马来了USDT'):
            self.assertTrue(a.valid_symbol(s))
        for s in ('','../BTCUSDT','BTC/USDT','aUSDT','ABC%2FUSDT','A\x00B','A B','A\\B'):
            self.assertFalse(a.valid_symbol(s))
    def test_url_encodes_both_path_segments(self):
        for interval in ('5m','1d'):
            for symbol in ('BTCUSDT','币安人生USDT','我踏马来了USDT'):
                filename=f'{symbol}-{interval}-2026-09.zip'
                url=a.archive_url(symbol,'monthly','2026-09',interval)
                self.assertEqual(url,f'{a.BASE}/monthly/klines/{quote(symbol,safe="")}/{interval}/{quote(filename,safe="")}')
                url.encode('ascii')
    def test_checksum_and_cache(self):
        symbol='币安人生USDT';data=b'archive test';sha=hashlib.sha256(data).hexdigest()
        for interval in ('5m','1d'):
            url=a.archive_url(symbol,'daily','2026-09-01',interval)
            with tempfile.TemporaryDirectory() as d:
                cache=Path(d)
                with patch.object(a,'get',side_effect=lambda u: (sha+'  test.zip\n').encode() if u==url+'.CHECKSUM' else data if u==url else self.fail(u)) as g:
                    self.assertEqual(a.verified_archive(symbol,'daily','2026-09-01',cache,interval),(data,sha))
                    self.assertEqual(g.call_count,2)
                    self.assertEqual(a.verified_archive(symbol,'daily','2026-09-01',cache,interval),(data,sha))
                    self.assertEqual(g.call_count,2)
                self.assertTrue((cache/symbol/f'{symbol}-{interval}-2026-09-01.zip').is_file())
    def test_full_universe_validated_before_limit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);uni=root/'symbols.txt';uni.write_text('BTCUSDT\nETHUSDT\n币安人生USDT\n我踏马来了USDT\n',encoding='utf-8-sig')
            import sys
            args=['archive','--interval','5m','--universe',str(uni),'--start','2026-09-01','--end','2026-09-02','--cache',str(root/'cache'),'--out',str(root/'out'),'--limit','3']
            def fake(s,*_):return {'symbol':s,'rows':0,'files':[],'errors':[]}
            with patch.object(sys,'argv',args),patch.object(a,'fetch_symbol',side_effect=fake) as f:
                a.main();self.assertEqual(f.call_count,3)

if __name__=='__main__':unittest.main()

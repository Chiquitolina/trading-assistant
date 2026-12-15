import unittest,io,zipfile
from datetime import date
from engine.live.data.market_intelligence_archive_v1 import parse,periods
class TestArchive(unittest.TestCase):
    def test_periods(self):
        self.assertEqual([(a,b) for a,b,*_ in periods(date(2026,9,1),date(2026,10,3))],[('monthly','2026-09'),('daily','2026-10-01'),('daily','2026-10-02')])
    def test_parse(self):
        f=io.BytesIO()
        with zipfile.ZipFile(f,'w') as z:z.writestr('test.csv','open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_base,taker_quote,ignore\n0,100,105,99,101,2,299999,200,3,1,100,0\n')
        self.assertEqual(parse(f.getvalue()).close_ms.iloc[0],300000)

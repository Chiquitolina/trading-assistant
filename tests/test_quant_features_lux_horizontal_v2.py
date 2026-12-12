import unittest
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
class LuxV2(unittest.TestCase):
    def bars(self,n=100):
        t=np.arange(1,n+1)*v2.STEP;c=100+np.sin(np.arange(n)*np.pi/7)*2+np.arange(n)*.01
        return pd.DataFrame(dict(close_ms=t,open=c,high=c+.1,low=c-.1,close=c,volume=1.,quote_volume=100.))
    def test_pivots_parity(self):
        f=self.bars()
        for s in ('HIGH','LOW'):self.assertEqual(v1.pivots(f,s),v2.pivots(f,s))
    def test_original_families(self):
        f=self.bars();a=v1.snapshot(f);b=[r for r in v2.snapshot(f) if not r['family'].startswith('CLOSE_') and -1<=r['distance_pct']<=8];key=lambda r:(r['family'],r['center'],r['anchor_times']);self.assertEqual(sorted(map(key,a)),sorted(map(key,b)))
    def test_prefix_and_activation(self):
        f=self.bars();a,k=v2.scan(f[:70]);d,h=v2.scan(f);cut=f.close_ms.iloc[69];pd.testing.assert_frame_equal(a,d[d.asof_ms<=cut].reset_index(drop=True));pd.testing.assert_frame_equal(k,h[h.signal_ms<=cut].reset_index(drop=True));self.assertTrue((h.signal_ms-h.asof_ms==v2.STEP).all());self.assertTrue((h.first_seen_ms<=h.asof_ms).all());self.assertTrue((d.known_ms<=d.asof_ms).all())
    def test_memory_reference_independence(self):
        f=self.bars();d,_=v2.scan(f);q=v2.memory_at(d,f,f.close_ms.iloc[-1]);old=q.copy();v2.compare(q,100);v2.compare(q,99);pd.testing.assert_frame_equal(q,old)
    def test_gap_reset(self):
        f=self.bars().drop(index=75);d,k=v2.scan(f);cut=77*v2.STEP;self.assertTrue(v2.memory_at(d,f,cut).empty);self.assertFalse((k.signal_ms==cut).any())
    def test_memory_expiry(self):
        f=self.bars();d,_=v2.scan(f);cut=f.close_ms.iloc[-1];q=v2.memory_at(d,f,cut,ttl=0);self.assertTrue(q.current.all());self.assertTrue((q.last_seen_ms==cut).all())
    def test_chart(self):
        from dashboard.views.quant_features_lux_horizontal_v2_view import chart
        f=self.bars();d,_=v2.scan(f);cut=f.close_ms.iloc[79];q=v2.memory_at(d,f,cut).head(5);g=chart(f,q,cut,100);self.assertEqual(len(g.data),2+len(q));self.assertTrue(all(pd.to_datetime(t.x,utc=True).max()<=v2.utc(cut) for t in g.data))
if __name__=='__main__':unittest.main()

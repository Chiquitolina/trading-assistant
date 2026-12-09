import tempfile, unittest, zipfile
from unittest.mock import patch
import numpy as np
import pandas as pd
from engine.live.data import quant_features_orderflow_v151 as m
from engine.live.data import quant_features_orderflow_v15 as dyn
from engine.live.data.quant_features_orderflow_v15_reconstruct import reconstruct_diagnostic
from engine.live.data.quant_features_footprint_v13 import paths, digest
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from dashboard.views.quant_features_orderflow_v15_chart import chart
from test_quant_features_orderflow_v14 import fixture,event,D,DAY

TFS=[1,3,5,15,60]

def modify(root, fn):
    p,c=paths(root,'TEST','2026-11-22')
    with zipfile.ZipFile(p) as z:rows=[v.split(',') for v in z.read('trades.csv').decode().splitlines()]
    rows=fn(rows)
    with zipfile.ZipFile(p,'w',compression=zipfile.ZIP_DEFLATED) as z:z.writestr('trades.csv','\n'.join(','.join(r) for r in rows)+'\n')
    h=digest(p);c.write_text(h+'  '+p.name);return {'2026-11-22':h}

def reconstruct(g,a,d,tfs=TFS):return m.reconstruct_compare(g,D,tfs,d,'TEST',a,D,D+DAY)

class Integrity(unittest.TestCase):
    def test_exact_parent_and_direct_all_tfs(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120);g[50,5]*=2
            old,new,diag,q=reconstruct(g,a,d)
            ref,_=reconstruct_diagnostic(g,D,TFS,d,'TEST',a,D,D+DAY)
            for tf in TFS:
                pd.testing.assert_frame_equal(old[tf],ref[tf]);self.assertTrue((~old[tf].valid | new[tf].valid).all())
            self.assertFalse(new[1].valid.iloc[50]);self.assertFalse(new[3].valid.iloc[16]);self.assertFalse(new[5].valid.iloc[10]);self.assertFalse(new[15].valid.iloc[3]);self.assertFalse(new[60].valid.iloc[0]);self.assertIn('QUOTE_MISMATCH',q[60].reason.iloc[0])
    def test_boundary_compensation_recovers_only_containing_tf(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120)
            def move(rows):
                rows[7*3+2][5]=str(D+8*60000);return rows
            a=modify(d,move);old,new,diag,q=reconstruct(g,a,d)
            self.assertEqual(int(diag.boundary_candidate.sum()),2)
            self.assertEqual(int(new[1].valid.sum()),118)
            for tf in TFS[1:]:
                self.assertEqual(int(old[tf].valid.sum()),len(old[tf])-1)
                self.assertTrue(new[tf].valid.all());self.assertEqual(q[tf].quality.eq('VERIFIED_TF_DIRECT').sum(),1)
                self.assertAlmostEqual(new[tf].buy_quote.sum()+new[tf].sell_quote.sum(),g[:,5].sum())
                # Raw intrabar signed path, not a sum of clipped candle extrema.
                k=7//tf;p,c=paths(d,'TEST','2026-11-22');raw=pd.concat(list(m.chunks(p)));v=raw[(raw.ms>=D+k*tf*60000)&(raw.ms<D+(k+1)*tf*60000)];path=np.r_[0.,np.cumsum(v.price*v.qty*np.where(v.maker.eq('true'),-1.,1.))]
                self.assertAlmostEqual(new[tf].delta_high.iloc[k],path.max());self.assertAlmostEqual(new[tf].delta_low.iloc[k],path.min());self.assertAlmostEqual(new[tf].delta_quote.iloc[k],path[-1])
    def test_verified_zero_and_unverified_zero(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120);a=modify(d,lambda rows:[r for i,r in enumerate(rows) if i//3!=10]);g[10,:4]=g[9,3];g[10,4:6]=0
            old,new,diag,q=reconstruct(g,a,d)
            self.assertFalse(old[1].valid.iloc[10]);self.assertTrue(new[1].valid.iloc[10]);self.assertEqual(q[1].quality.iloc[10],'VERIFIED_NO_TRADES');self.assertEqual(diag.minute_quality.iloc[0],'VERIFIED_NO_TRADES')
            r=new[1].iloc[10];self.assertEqual(r.delta_quote,0);self.assertEqual(r.delta_high,0);self.assertEqual(r.delta_low,0);self.assertTrue(np.isnan(r.delta_pct));self.assertTrue(np.isnan(r.poc_price));self.assertEqual(dyn.segmented_cvd(new[1],1).segment.nunique(),1)
            self.assertTrue(new[60].valid.all());self.assertEqual(dyn.segmented_cvd(new[60],60).segment.nunique(),1)
            g[10,:4]+=1;_,v,_,q=reconstruct(g,a,d);self.assertFalse(v[1].valid.iloc[10]);self.assertFalse(v[60].valid.iloc[0]);self.assertIn('UNVERIFIED_EMPTY_MINUTE',q[60].reason.iloc[0])
    def test_missing_archive_never_zero_filled(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,60);g[10,:4]=g[9,3];g[10,4:6]=0
            _,v,_,q=reconstruct(g,{},d);self.assertFalse(v[1].valid.any());self.assertTrue(v[1].delta_quote.isna().all());self.assertTrue(q[60].quality.eq('MISSING_DATA').all())
    def test_price_mismatch_and_unresolved_break(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,180);g[80,1]=999
            old,new,_,q=reconstruct(g,a,d);self.assertFalse(new[60].valid.iloc[1]);self.assertIn('HIGH_MISMATCH',q[60].reason.iloc[1]);x=dyn.segmented_cvd(new[60],60);self.assertTrue(np.isnan(x.close.iloc[1]));self.assertEqual(x.open.iloc[2],0);self.assertEqual(x.segment.nunique(),2)
    def test_prefix_unchanged_and_chunks(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120);orig=m.chunks
            def split(p):
                for x in orig(p):
                    for i in range(0,len(x),7):yield x.iloc[i:i+7]
            _,new,_,_=reconstruct(g,a,d)
            with patch.object(m,'chunks',split):_,p,_,_=reconstruct(g[:60],a,d)
            for tf in TFS:pd.testing.assert_frame_equal(new[tf].iloc[:len(p[tf])].reset_index(drop=True),p[tf],check_exact=False,rtol=1e-12,atol=1e-9)
    def test_checksum_and_order_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,60);p,c=paths(d,'TEST','2026-11-22');c.write_text('0'*64+'  '+p.name)
            with self.assertRaises(ValueError):reconstruct(g,a,d)
            def reverse(rows):rows[1],rows[2]=rows[2],rows[1];return rows
            a=modify(d,reverse)
            with self.assertRaises(ValueError):reconstruct(g,a,d)
    def test_pre_chart_no_future_and_mode(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,60);_,new,_,_=reconstruct(g,a,d);b,t=aggregate(g,D,1);r=event(g);fig,_,x,ev,post=chart(b,t,r,new[1],False,80,30)
            self.assertEqual(x.close_ms.max(),r.close_ms);self.assertTrue(ev.known_ms.le(r.close_ms).all());self.assertTrue(post.empty);fig.to_json()
    def test_boundary_at_tf_edge_still_requires_own_reconciliation(self):
        with tempfile.TemporaryDirectory() as d:
            g,a=fixture(d,120)
            def move(rows):rows[59*3+2][5]=str(D+60*60000);return rows
            a=modify(d,move);_,new,diag,q=reconstruct(g,a,d)
            self.assertEqual(int(diag.boundary_candidate.sum()),2)
            # Shift changes close of first hour and open of next, despite <1% volume.
            self.assertFalse(new[60].valid.any());self.assertIn('CLOSE_MISMATCH',q[60].reason.iloc[0]);self.assertIn('OPEN_MISMATCH',q[60].reason.iloc[1])

if __name__=='__main__':unittest.main()

import gzip
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_atlas_flow as f
from engine.live.data import quant_features_lux_micro_v1 as v


class TestMicroAtlas(unittest.TestCase):
    def setUp(self):
        self.lo=v.ms("2026-11-17")
        self.p=pd.DataFrame(dict(close_ms=np.arange(self.lo+v.MIN,self.lo+6*v.MIN,v.MIN),
             open=100.,high=100.,low=100.,close=100.,volume=3.,quote_volume=300.))

    def test_archive_maker_side_and_chunk_merge(self):
        rows=["agg_trade_id,price,quantity,first_trade_id,last_trade_id,transact_time,is_buyer_maker"]
        i=0
        for t in self.p.close_ms:
            for j,qty,flag in [(0,1,"false"),(1,2,"true")]:
                i+=1;rows.append(f"{i},100,{qty},{i},{i},{t-v.MIN+j*500}, {flag}".replace(", ",","))
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"trades.zip"
            with zipfile.ZipFile(p,"w") as z:z.writestr("trades.csv","\n".join(rows))
            m,c,stats=f.aggregate_archive(p,self.lo,self.lo+f.DAY,chunk_size=3)
        self.assertEqual(stats["records"],10)
        self.assertEqual(stats["id_gap_transitions"],0)
        self.assertEqual(int(c.records.sum()),10)
        self.assertTrue((m.buy_quote==100).all())
        self.assertTrue((m.sell_quote==200).all())
        audit=f.audit_minutes(self.p,m)
        self.assertTrue(audit.valid.all())
        z=f.five_from_minutes(audit)
        self.assertTrue(bool(z.valid.iloc[0]));self.assertEqual(z.delta_quote.iloc[0],-500)

    def test_invalid_and_missing_flow(self):
        m=self.p.copy();m["buy_quote"]=100.;m["sell_quote"]=200.;m["records"]=2
        m.loc[0,"high"]=101.
        m=m.iloc[:-1]
        audit=f.audit_minutes(self.p,m)
        self.assertEqual(int(audit.valid.sum()),3)
        self.assertTrue(audit.loc[[0,4],"delta_quote"].isna().all())
        self.assertFalse(bool(f.five_from_minutes(audit).valid.iloc[0]))
        self.assertTrue(f.five_from_minutes(audit).delta_quote.isna().all())

    def test_invalid_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"bad.zip"
            with zipfile.ZipFile(p,"w") as z:z.writestr("x.csv",f"1,100,1,1,1,{self.lo},bad\n")
            with self.assertRaises(ValueError):f.aggregate_archive(p,self.lo,self.lo+f.DAY)

    def test_no_partial_baseline_no_fake_zero(self):
        t=np.arange(self.lo+a.STEP,self.lo+16*a.STEP,a.STEP)
        b=pd.DataFrame({"close_ms":t,"close":100.})
        x=pd.DataFrame(dict(close_ms=t,valid=True,buy_quote=100.,sell_quote=50.,delta_quote=50.))
        x.loc[0,"valid"]=False
        z=a.flow_features(b,x)
        self.assertTrue(np.isnan(z.buy_quote.iloc[0]))
        self.assertTrue(np.isnan(z.buy_quote_ratio.iloc[12]))
        self.assertAlmostEqual(z.buy_quote_ratio.iloc[13],1)
        empty=x.iloc[0:0]
        self.assertFalse(a.flow_features(b,empty).valid.any())

    def test_causal_features_future_unchanged(self):
        t=np.arange(self.lo+a.STEP,self.lo+18*a.STEP,a.STEP)
        b=pd.DataFrame(dict(close_ms=t,close=np.linspace(100,101,len(t))))
        x=pd.DataFrame(dict(close_ms=t,valid=True,buy_quote=100.,sell_quote=50.,delta_quote=50.))
        expected=a.flow_features(b,x).iloc[:15].copy()
        x.loc[15:,"buy_quote"]=1000000.
        b.loc[15:,"close"]=900.
        pd.testing.assert_frame_equal(expected,a.flow_features(b,x).iloc[:15])

    def test_classification_requires_real_flow_and_defense(self):
        t=self.lo+a.STEP
        c=pd.DataFrame(dict(contact_ms=[t,t,t],side=[1,1,-1],close=100.,atr=1.,defense=[True,False,True],breakout=[False,True,False]))
        x=pd.DataFrame(dict(close_ms=[t],valid=True,buy_quote=90.,sell_quote=10.,delta_quote=80.,
            buy_share=.9,sell_share=.1,buy_quote_ratio=2.,sell_quote_ratio=.2,total_ratio=2.,price_change_bps=2.,delta_share=.8))
        z=a.annotate(c,x)
        self.assertEqual(z.absorption_candidate.tolist(),[True,False,False])
        self.assertFalse(a.annotate(c,x.iloc[:0]).absorption_candidate.any())

    def test_map_causal(self):
        t=np.arange(self.lo+a.STEP,self.lo+310*a.STEP,a.STEP)
        x=np.arange(len(t))
        b=pd.DataFrame(dict(close_ms=t,high=100+np.sin(x),low=98+np.sin(x),close=99+np.sin(x)))
        m=a.pre_maps(b,self.lo+288*a.STEP)
        self.assertTrue((m.level_first_known_ms<=m.map_available_ms).all())
        self.assertTrue((m.map_available_ms<m.cut_ms).all())
        altered=b.copy();altered.loc[305:,"high"]=1000
        pd.testing.assert_frame_equal(m[m.cut_ms<t[305]].reset_index(drop=True),a.pre_maps(altered,self.lo+288*a.STEP).query("cut_ms < @t[305]").reset_index(drop=True))


if __name__=="__main__":unittest.main()

import unittest,tempfile,zipfile,json
from unittest.mock import patch
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_orderflow_v14 as f
from engine.live.data.quant_features_orderflow_audit_v14 import run_audit
from engine.live.data.quant_features_footprint_v13 import paths,dayms,digest,DAY
from engine.live.data.quant_features_geometry_v12 import enrich
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from dashboard.views.quant_features_orderflow_v14_chart import chart

D=dayms('2026-11-22')

def fixture(root,n=1440,side='SHORT'):
    grid=np.zeros((n,7));raw=[];aid=0
    for i in range(n):
        # Prices match exact open/high/low/close; three chronological prints.
        prices=([100,102,101] if side=='SHORT' else [102,100,101]);
        if 20<=i<25:
            prices=([101,103,102],[104,106,105],[109,110,109],[107,106,107],[110,112,111])[i-20] if side=='SHORT' else ([119,117,118],[116,114,115],[111,110,111],[113,114,113],[110,108,109])[i-20]
        qs=[1,2,1];maker=[False,True,False];
        for j,(pr,q,m) in enumerate(zip(prices,qs,maker)):
            aid+=1;raw.append(f'{aid},{pr},{q},{aid},{aid},{D+i*60000+j*10000},{str(m).lower()}')
        grid[i]=[prices[0],max(prices),min(prices),prices[-1],sum(qs),sum(a*b for a,b in zip(prices,qs)),50]
    p,c=paths(root,'TEST','2026-11-22');p.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(p,'w',compression=zipfile.ZIP_DEFLATED) as z:z.writestr('trades.csv','\n'.join(raw)+'\n')
    h=digest(p);c.write_text(h+'  '+p.name);return grid,{'2026-11-22':h}

def event(grid,side='SHORT'):
    b,t=aggregate(grid,D,1);base,h1,valley,h2=(101,110,106,112) if side=='SHORT' else (119,110,114,108)
    row=dict(symbol='TEST',tf=1,direction=side,pair_id=side,stage='FORMATION',base_ms=int(t[20]),anchor_ms=int(t[22]),valley_ms=int(t[23]),h2_ms=int(t[24]),close_ms=int(t[24]),entry_ms=int(t[25]),base_price=base,h1_price=h1,h2_price=h2,base_atr=2.,pullback_ratio=4/9,first_impulse_atr=4.5,second_impulse_atr=3.,height_atr=1.,speed_ratio=.7,impulse_atr=6.,impulse_percentile=99.,move_pct=12.,return_5=1.,mfe_5=2.,mae_5=.5)
    return enrich(pd.DataFrame([row])).iloc[0]

class Flow(unittest.TestCase):
    def test_all_tfs_exact_sequence(self):
        with tempfile.TemporaryDirectory() as d:
            grid,arc=fixture(d);fs=f.reconstruct(grid,D,[1,3,5,15,60],d,'TEST',arc,D,D+DAY)
            for tf,x in fs.items():
                self.assertEqual(len(x),1440//tf);self.assertTrue(x.valid.all());self.assertAlmostEqual(x.buy_quote.sum()+x.sell_quote.sum(),grid[:,5].sum())
            a=fs[1].iloc[0];self.assertEqual(a.buy_quote,201);self.assertEqual(a.sell_quote,204);self.assertEqual(a.delta_quote,-3);self.assertEqual(a.delta_high,100);self.assertEqual(a.delta_low,-104)
            self.assertEqual(fs[3].iloc[0].delta_high,100);self.assertEqual(fs[3].iloc[0].delta_low,-110);self.assertEqual(fs[3].iloc[0].delta_quote,-9)
    def test_chunk_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            grid,arc=fixture(d,60);orig=f.chunks
            def split(p):
                for x in orig(p):
                    for i in range(0,len(x),2):yield x.iloc[i:i+2]
            with patch.object(f,'chunks',split):fs=f.reconstruct(grid,D,[1,60],d,'TEST',arc,D,D+DAY)
            ref=f.reconstruct(grid,D,[1,60],d,'TEST',arc,D,D+DAY)
            for tf in fs:pd.testing.assert_frame_equal(fs[tf],ref[tf],check_exact=False,rtol=1e-12)
    def test_gap_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as d:
            grid,arc=fixture(d,60);grid[1,5]*=2;fs=f.reconstruct(grid,D,[1,3,60],d,'TEST',arc,D,D+DAY)
            self.assertFalse(fs[1].valid.iloc[1]);self.assertFalse(fs[3].valid.iloc[0]);self.assertFalse(fs[60].valid.iloc[0]);cvd=f.cvd_ohlc(fs[1]);self.assertTrue(np.isnan(cvd.close.iloc[1]));self.assertEqual(cvd.open.iloc[2],0)
            empty=f.reconstruct(grid,D,[1],d,'TEST',{},D,D+DAY)[1];self.assertFalse(empty.valid.any());self.assertTrue(empty.delta_quote.isna().all())
    def test_profile_and_stack(self):
        r=f.profile(np.array([0.,10.,30.,4.]),np.array([2.,2.,5.,10.]),100,104)
        self.assertEqual(r[:4],[102.5,.625,102.,104.]);self.assertEqual(r[4],2);self.assertEqual(r[6],2)
    def test_pair_and_future_independence(self):
        for side in ('LONG','SHORT'):
            with tempfile.TemporaryDirectory() as d:
                grid,arc=fixture(d,60,side);x=f.reconstruct(grid,D,[1],d,'TEST',arc,D,D+DAY)[1];r=event(grid,side);a=f.pair_flow(x,r);self.assertEqual(a[f.STATUS],'OK');self.assertAlmostEqual(a['cvd_h2_minus_h1'],x.delta_quote.iloc[23:25].sum());self.assertEqual(a['i1_agg_records'],9);self.assertEqual(a['pb_agg_records'],3)
                y=x.copy();y.loc[25:,'delta_quote']=1e12;self.assertEqual(a,f.pair_flow(y,r));y.loc[23,'valid']=False;self.assertEqual(f.pair_flow(y,r)[f.STATUS],'MISSING_OR_UNRECONCILED')
    def test_chart_blind(self):
        with tempfile.TemporaryDirectory() as d:
            grid,arc=fixture(d,60);b,t=aggregate(grid,D,1);x=f.reconstruct(grid,D,[1],d,'TEST',arc,D,D+DAY)[1];r=event(grid);fig,_,v=chart(b,t,r,x,False,80,30);self.assertEqual(int(v.close_ms.max()),r.close_ms);self.assertEqual(len(fig.data[0].x),25);self.assertEqual(sum(tr.type=='candlestick' for tr in fig.data),2);fig.to_json()
    def test_checksum_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            grid,arc=fixture(d,60);p,c=paths(d,'TEST','2026-11-22');c.write_text('0'*64+'  '+p.name)
            with self.assertRaises(ValueError):f.reconstruct(grid,D,[1],d,'TEST',arc,D,D+DAY)
    def test_resume_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);raw=root/'raw';grid,arc=fixture(raw);ds=root/'data';ds.mkdir();np.savez_compressed(ds/'TEST.npz',values=grid,origin_ms=np.int64(D));h=digest(ds/'TEST.npz');(ds/'TEST.json').write_text(json.dumps(dict(symbol='TEST',sha256=h)));(ds/'plan.json').write_text(json.dumps(dict(origin_ms=D,end_ms=D+DAY)))
            parent=root/'parent';(parent/'events').mkdir(parents=True);e=parent/'events/TEST.csv.gz';pd.DataFrame([event(grid)]).to_csv(e,index=False);old=digest(e);s=dict(phase='COMPLETE',version='UQ_FEATURES_V1',dataset=str(ds),dataset_sha256='x',symbols=['TEST'],tfs=[1],horizons=[5],formation_pairs=1,source_hashes={'TEST':h},file_hashes={'events/TEST.csv.gz':old},calibration_end_ms=D,development_end_ms=D+DAY//2,end_ms=D+DAY);(parent/'summary.json').write_text(json.dumps(s));out=root/'out'
            args=([parent],raw,out,'2026-11-22','2026-11-22')
            with patch('engine.live.data.quant_features_orderflow_audit_v14.matrix',side_effect=RuntimeError('interrupt')):
                with self.assertRaises(RuntimeError):run_audit(*args,reserve_gib=1)
            self.assertTrue((out/'RUNNING').exists())
            with patch.object(f,'reconstruct',side_effect=AssertionError('recomputed')):result=run_audit(*args,reserve_gib=1)
            self.assertEqual(result['flow_status_counts'],{'OK':1});self.assertGreater(result['matrix_rows'],0);self.assertEqual(digest(e),old);self.assertFalse((out/'RUNNING').exists());self.assertEqual(run_audit(*args,reserve_gib=1),result)
if __name__=='__main__':unittest.main()

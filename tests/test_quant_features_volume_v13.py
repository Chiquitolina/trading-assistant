import unittest,tempfile,json,zipfile
from unittest.mock import patch
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_volume_v13 as vol
from engine.live.data.quant_features_geometry_v12 import enrich
from engine.live.data.quant_features_geometry_audit_v12 import sha
from engine.live.data.quant_features_volume_audit_v13 import run_audit
from engine.live.data.quant_features_footprint_v13 import footprint,paths,dayms,digest
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from dashboard.views.quant_features_volume_v13_chart import chart,overlay_footprint


def fixture(tf=1,side='SHORT'):
    bars=np.tile([105,106,104,105,1,100,50],(32,1)).astype(float)
    if side=='SHORT':
        bars[20:25,:4]=[[101,104,100,103],[105,108,103,107],[109,110,108,109],[107,108,106,107],[110,112,109,111]]
        base,h1,valley,h2=100,110,106,112
    else:
        bars[20:25,:4]=[[119,120,116,117],[115,117,112,113],[111,112,110,111],[113,114,112,113],[110,111,108,109]]
        base,h1,valley,h2=120,110,114,108
    bars[20:25,5]=[200,300,400,600,200]
    # Repeat minute observations; volume sums exactly to original TF.
    grid=np.repeat(bars,tf,axis=0);grid[:,4:6]/=tf
    b,t=aggregate(grid,0,tf)
    r=dict(symbol='TEST',tf=tf,direction=side,stage='FORMATION',pair_id=side+str(tf),base_ms=int(t[20]),anchor_ms=int(t[22]),valley_ms=int(t[23]),h2_ms=int(t[24]),close_ms=int(t[24]),entry_ms=int(t[24]+60000),base_price=base,h1_price=h1,h2_price=h2,base_atr=2.,pullback_ratio=.4,first_impulse_atr=5.,second_impulse_atr=3.,height_atr=1.,impulse_atr=6.,impulse_percentile=99.,move_pct=12.,return_5=1.,mfe_5=2.,mae_5=.5)
    return grid,b,t,enrich(pd.DataFrame([r])).iloc[0]

class Volume(unittest.TestCase):
    def test_all_tf_both_sides(self):
        for tf in (1,3,5,15,60):
            for side in ('SHORT','LONG'):
                grid,b,t,r=fixture(tf,side);f=vol.pair_volume(b,t,r)
                self.assertEqual(f[vol.STATUS],'OK');self.assertAlmostEqual(f['volume_baseline_quote'],100);self.assertAlmostEqual(f['valley_volume_rel'],6);self.assertAlmostEqual(f['pullback_volume_mean_rel'],6);self.assertAlmostEqual(f['pullback_volume_peak_rel'],6);self.assertAlmostEqual(f['pullback_vs_impulse1_volume'],2);self.assertAlmostEqual(f['impulse2_vs_impulse1_volume'],2/3);self.assertAlmostEqual(f['h2_vs_h1_volume'],.5);self.assertAlmostEqual(f['pullback_efficiency'],2/6);self.assertAlmostEqual(f['volume_concentration'],600/1700);self.assertEqual(f['impulse1_bars']+f['pullback_bars']+f['impulse2_bars'],5)
    def test_causal_and_gap(self):
        grid,b,t,r=fixture();a=vol.pair_volume(b,t,r);b[25:,:]=1e8;self.assertEqual(a,vol.pair_volume(b,t,r));b[23]=np.nan;self.assertEqual(vol.pair_volume(b,t,r)[vol.STATUS],'INVALID_ANCHOR')
        grid,b,t,r=fixture();b[21]=np.nan;self.assertEqual(vol.pair_volume(b,t,r)[vol.STATUS],'GAP')
        grid,b,t,r=fixture();b[2]=np.nan;f=vol.pair_volume(b,t,r);self.assertEqual(f[vol.STATUS],'NO_BASELINE');self.assertTrue(np.isnan(f['valley_volume_rel']));self.assertEqual(f['pullback_vs_impulse1_volume'],2)
    def test_zero_and_empty(self):
        grid,b,t,r=fixture();b[:20,5]=0;self.assertEqual(vol.pair_volume(b,t,r)[vol.STATUS],'NO_BASELINE')
        e=pd.DataFrame(columns=['symbol','tf','direction','stage','close_ms']);self.assertEqual(len(vol.build_features(e,grid,0)),0)
    def test_join_stages_and_filters(self):
        grid,b,t,r=fixture();e=pd.DataFrame([r,r.copy()]).reset_index(drop=True);e.loc[1,'stage']='CONFIRM_1';e.loc[1,'close_ms']=t[25];f=vol.build_features(e,grid,0);j=vol.join_features(e,f);self.assertEqual(len(j),2);self.assertEqual(len(vol.apply_volume_ranges(j,{'valley_volume_rel':(6,6)})),2);self.assertEqual(len(vol.apply_volume_ranges(j,{'valley_volume_rel':(0,1)})),0)
        with self.assertRaises(ValueError):vol.join_features(e,f.iloc[:0])
        for d in ('valley_volume_rel_x_depth','pullback_volume_mean_rel_x_depth'):
            self.assertEqual(sum(len(x) for k,l,x in vol.volume_groups(j) if k==d),2)
    def test_chart_blind(self):
        grid,b,t,r=fixture();r=pd.Series({**r.to_dict(),**vol.pair_volume(b,t,r)});fig,_=chart(b,t,r,False,80,30,True);self.assertEqual(len(fig.data[0].x),25);self.assertEqual(float(fig.data[1].y[23]),6);self.assertEqual(fig.data[1].marker.color[23],'#e6ad55');fig.to_json()
    def test_runner_checkpoint_resume_and_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/'data';data.mkdir();grid,b,t,r=fixture();np.savez_compressed(data/'TEST.npz',values=grid,origin_ms=np.int64(0));h=sha(data/'TEST.npz');(data/'TEST.json').write_text(json.dumps(dict(symbol='TEST',sha256=h)));(data/'plan.json').write_text(json.dumps(dict(origin_ms=0,end_ms=len(grid)*60000)))
            run=root/'parent';(run/'events').mkdir(parents=True);p=run/'events/TEST.csv.gz';pd.DataFrame([r]).to_csv(p,index=False);old=sha(p);s=dict(phase='COMPLETE',version='UQ_FEATURES_V1',dataset=str(data),dataset_sha256='x',symbols=['TEST'],tfs=[1],horizons=[5],formation_pairs=1,source_hashes={'TEST':h},file_hashes={'events/TEST.csv.gz':old},calibration_end_ms=0,development_end_ms=1900000,end_ms=2200000);(run/'summary.json').write_text(json.dumps(s));out=root/'out'
            with patch('engine.live.data.quant_features_volume_audit_v13.RESERVE',0):
                with patch('engine.live.data.quant_features_volume_audit_v13.matrix',side_effect=RuntimeError('interrupt')):
                    with self.assertRaises(RuntimeError):run_audit([run],out)
                self.assertTrue((out/'RUNNING').exists());self.assertTrue((out/'features/parent/TEST.csv.json').exists())
                with patch('engine.live.data.quant_features_volume_v13.build_features',side_effect=AssertionError('recomputed')):result=run_audit([run],out)
                self.assertEqual(result['formation_pairs'],1);self.assertEqual(result['volume_status_counts'],{'OK':1});self.assertEqual(sha(p),old);self.assertFalse((out/'RUNNING').exists());self.assertGreater(result['matrix_rows'],0);self.assertEqual(run_audit([run],out),result)
    def test_footprint_exact_boundary_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=dayms('2026-11-01');p,c=paths(tmp,'TEST','2026-11-01');p.parent.mkdir();raw='agg_trade_id,price,quantity,first_trade_id,last_trade_id,transact_time,is_buyer_maker\n'+f'1,100,1,1,1,{d},true\n2,101,2,2,2,{d+59999},false\n3,101,1,3,3,{d+60000},false\n4,102,1,4,4,{d+119999},true\n';
            with zipfile.ZipFile(p,'w') as z:z.writestr('trades.csv',raw)
            c.write_text(digest(p)+'  '+p.name);b=np.array([[100,101,100,101,3,302,50],[101,102,101,102,2,203,50]],float);t=np.array([d+60000,d+120000]);f,cov,_=footprint(tmp,'TEST',b,t,1,4);self.assertEqual(set(cov.status),{'RECONCILED_1PCT'});self.assertAlmostEqual(f.buy_quote.sum(),303);self.assertAlmostEqual(f.sell_quote.sum(),202);self.assertEqual(int(cov.agg_records.sum()),4)
            b[1,5]=1000;f,cov,_=footprint(tmp,'TEST',b,t,1,4);self.assertEqual(len(f.close_ms.unique()),1);self.assertEqual(cov.status.iloc[1],'NOT_RECONCILED');f,cov,_=footprint(tmp,'ABSENT',b,t,1,4);self.assertTrue(f.empty);self.assertEqual(set(cov.status),{'MISSING_ARCHIVE'})
            c.write_text('0'*64+'  '+p.name)
            with self.assertRaises(ValueError):footprint(tmp,'TEST',b,t,1,4)
    def test_overlay(self):
        grid,b,t,r=fixture();r=pd.Series({**r.to_dict(),**vol.pair_volume(b,t,r)});fig,_=chart(b,t,r);n=len(fig.data);f=pd.DataFrame([dict(close_ms=t[23],price=106.5,buy_quote=50.,sell_quote=100.)]);overlay_footprint(fig,f,1);self.assertEqual(len(fig.data),n+4);self.assertEqual(fig.data[n].y[0],106.5);fig.to_json()
if __name__=='__main__':unittest.main()

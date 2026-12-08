import unittest
import tempfile,json,hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_geometry_v12 import enrich,apply_ranges,visible_fields,select_cohort,evaluate,groups,matrix_for_cohort
from engine.live.data.quant_features_geometry_audit_v12 import run_audit,sha
from dashboard.views.quant_features_geometry_v12_chart import anchors,chart


def event(direction='SHORT',**kwargs):
    base,h1,valley,h2=(100,110,106,112) if direction=='SHORT' else (120,110,114,108)
    x=dict(symbol='TEST',tf=1,direction=direction,base_price=base,h1_price=h1,h2_price=h2,base_atr=2.,pullback_ratio=.4,first_impulse_atr=5.,second_impulse_atr=3.,height_atr=1.,extension_pct=100*2/110,speed_ratio=.7,impulse_atr=6.,impulse_percentile=99.,move_pct=12.,base_ms=60000,anchor_ms=180000,valley_ms=240000,h2_ms=300000,close_ms=300000,entry_ms=360000,pair_id='a',stage='FORMATION',return_5=1.,mfe_5=2.,mae_5=.5)
    x.update(kwargs);return x

class Geometry(unittest.TestCase):
    def test_both_directions(self):
        f=enrich(pd.DataFrame([event(),event('LONG')]))
        np.testing.assert_allclose(f.valley_price,[106,114]);np.testing.assert_allclose(f.pullback_impulse_pct,40);np.testing.assert_allclose(f.pullback_price_pct,400/110);np.testing.assert_allclose(f.pullback_atr,2);self.assertTrue(f.geometry_atr_consistent.all())
    def test_missing_atr_and_deep_pullback(self):
        f=enrich(pd.DataFrame([event(base_atr=np.nan),event(pullback_ratio=1.2,second_impulse_atr=7.),event(pullback_ratio=-1)]))
        self.assertTrue(f.geometry_valid.iloc[0]);self.assertTrue(np.isnan(f.pullback_atr.iloc[0]));self.assertAlmostEqual(f.pullback_impulse_pct.iloc[1],120);self.assertFalse(f.geometry_valid.iloc[2]);self.assertTrue(np.isnan(f.valley_price.iloc[2]))
    def test_filter_inclusive_and_no_mutation(self):
        e=pd.DataFrame([event(),event(pullback_ratio=.1)]);f=enrich(e);self.assertEqual(len(apply_ranges(f,{'pullback_impulse_pct':(40,40)})),1);self.assertNotIn('valley_price',e)
        with self.assertRaises(ValueError):apply_ranges(f,{'pullback_atr':(2,1)})
    def test_fixed_cohort_no_replacement(self):
        e=enrich(pd.DataFrame([event(),event(pair_id='b',h2_ms=360000,close_ms=360000,pullback_ratio=.8),event(pair_id='c',anchor_ms=120000),event(pair_id='a',stage='CONFIRM_1',close_ms=360000,entry_ms=420000)]))
        f=select_cohort(e,'M1>=5');self.assertEqual(set(f.pair_id),{'c'});self.assertEqual(len(apply_ranges(f,{'pullback_impulse_pct':(70,100)})),0)
    def test_post_boundary_and_blind_export(self):
        e=enrich(pd.DataFrame([event(),event(entry_ms=420000)]));a,b=evaluate(e,5,0,660000);self.assertEqual((len(a),len(b)),(2,1));self.assertNotIn('return_5',visible_fields(e,False));self.assertNotIn('entry_ms',visible_fields(e,False));self.assertIn('return_5',visible_fields(e,True))
    def test_bins_and_factorial_partition(self):
        e=enrich(pd.DataFrame([event(),event(pullback_ratio=1.0),event(pullback_ratio=np.nan)]));g=list(groups(e));self.assertEqual(sum(len(x) for k,_,x in g if k=='pullback_impulse_pct'),3);self.assertEqual(sum(len(x) for k,_,x in g if k=='factorial'),3);self.assertEqual(len(next(x for k,l,x in g if k=='pullback_impulse_pct' and l=='100+')),1)
    def test_actual_chart_anchors_and_blind_boundary(self):
        t=np.arange(1,9)*60000;b=np.array([[101,102,100,101,1,1,50],[106,111,105,110,1,1,75],[109,110,108,109,1,1,90],[107,108,106,107,1,1,60],[110,112,109,111,1,1,80],[110,113,109,112,1,1,84],[109,112,108,110,1,1,72],[108,110,107,109,1,1,60]],float)
        row=enrich(pd.DataFrame([event()])).iloc[0];ix,p,a=anchors(b,t,row);self.assertEqual(ix,[0,2,3,4]);self.assertFalse(a['h1_is_pre_impulse_extreme']);fig,_=chart(b,t,row,False);self.assertEqual(len(fig.data[0].x),5);fig,_=chart(b,t,row,True,post=2);self.assertEqual(len(fig.data[0].x),7)
        with self.assertRaises(ValueError):anchors(b,t,row.copy().set_axis(row.index).where(row.index!='valley_price',105))
    def test_matrix_and_parent_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/'parent';(p/'events').mkdir(parents=True);e=pd.DataFrame([event()]);f=p/'events/TEST.csv.gz';e.to_csv(f,index=False);s=dict(phase='COMPLETE',version='UQ_FEATURES_V1',symbols=['TEST'],tfs=[1],dataset=str(root/'data'),dataset_sha256='test',file_hashes={'events/TEST.csv.gz':sha(f)},formation_pairs=1,horizons=[5],calibration_end_ms=0,development_end_ms=660000,end_ms=1320000);(p/'summary.json').write_text(json.dumps(s));old=sha(f);out=root/'result';r=run_audit([p],out);self.assertEqual(r['formation_pairs'],1);self.assertEqual(sha(f),old);m=pd.read_csv(out/'geometry_matrix.csv');x=m[(m.profile=='M1>=5')&(m.dimension=='baseline')];self.assertEqual(x.dev_evaluable.iloc[0],1);self.assertEqual(x.dev_mean_pct.iloc[0],1);self.assertTrue((out/'summary.json').exists());f.write_bytes(b'bad');
            with self.assertRaises(ValueError):run_audit([p],root/'bad')

if __name__=='__main__':unittest.main()

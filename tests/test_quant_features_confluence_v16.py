import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from engine.live.data import quant_features_confluence_v16 as c
from engine.live.data import quant_features_confluence_audit_v16 as a
from engine.live.data import quant_features_orderflow_v151 as integrity
from engine.live.data import quant_features_volume_v13 as vol
from engine.live.data.quant_features_orderflow_v15 import align
from engine.live.data.quant_features_orderflow_v14 import COLUMNS
from engine.live.data.rsi_pump_divergence_v2 import aggregate
from engine.live.data.quant_features_footprint_v13 import digest
from dashboard.views.quant_features_confluence_v16_chart import chart
from test_quant_features_orderflow_v14 import fixture,event,D,DAY


def row_for(g,side='SHORT'):
    r=event(g,side).copy();r['rsi_h1']=90 if side=='SHORT' else 10;r['rsi_h2']=75 if side=='SHORT' else 25;r['h2_vs_h1_volume']=.8;r['impulse2_vs_impulse1_volume']=.6
    for k,v in [('mfe_atr_5',1.5),('mae_atr_5',.25),('return_atr_5',.5)]:r[k]=v
    return r

def synthetic(n=160,tf=1,side='SHORT'):
    t=D+np.arange(1,n+1)*tf*60000;z=np.arange(n);sg=1 if side=='SHORT' else -1;pr=100+sg*(np.sin(z*.4)*4+z*.03);cv=sg*(np.sin(z*.4)*100-z*2);delta=np.diff(np.r_[0,cv]);b=np.column_stack([pr,pr+1,pr-1,pr,np.ones(n)*2,np.ones(n)*1000,50+sg*(np.sin(z*.4)*10-z*.02)])
    f=pd.DataFrame(np.zeros((n,len(COLUMNS))),columns=COLUMNS);f['close_ms']=t;f['valid']=True;f['delta_quote']=delta;f['delta_high']=np.maximum(delta,0);f['delta_low']=np.minimum(delta,0);f['buy_quote']=(1000+delta)/2;f['sell_quote']=(1000-delta)/2;f['delta_pct']=delta/10;f['poc_rel']=.5
    return b,t,f

class Confluence(unittest.TestCase):
    def test_outcomes(self):
        self.assertEqual(c.outcome([1,.3,.4,2,np.nan],[.5,.2,2,2,.2],[.1,.01,-1,.2,0]).tolist(),['GOOD_LOW_ADVERSE','NO_FOLLOWTHROUGH','ADVERSE','MIXED','CENSORED'])
    def test_pivots_confirmation_and_gap(self):
        v=[0,1,5,2,1,0,7,2,1];s=[1]*9;self.assertEqual(c.pivots(v,s).tolist(),[2,6]);s[7]=np.nan;self.assertEqual(c.pivots(v,s).tolist(),[2]);self.assertEqual(c.confirmed(np.array([2,6]),0,3).tolist(),[])
    def test_multiscale_prefix_and_all_tfs_both_sides(self):
        for tf in (1,3,5,15,60):
            for side,sg in [('SHORT',1),('LONG',-1)]:
                b,t,f=synthetic(160,tf,side);x=align(t,f,tf);full=c.structure_context(b,t,x);part=c.structure_context(b[:131],t[:131],align(t[:131],f.iloc[:131],tf))
                for n in c.SCALES:
                    p,e=c.structure_at(full,130,n,sg,True);q,g=c.structure_at(part,130,n,sg,True)
                    np.testing.assert_allclose(list(p.values()),list(q.values()),equal_nan=True);self.assertEqual(e,g);self.assertTrue(all(r['known_ms']<=t[130] for r in e))
    def test_missing_is_unknown(self):
        b,t,f=synthetic();f.loc[110,'valid']=False;x=align(t,f,1);p,_=c.structure_at(c.structure_context(b,t,x),130,24,1);self.assertTrue(np.isnan(p['p_price_cvd_div_24']))
    def test_pair_feature_prefix(self):
        for side in ('SHORT','LONG'):
            with tempfile.TemporaryDirectory() as d:
                g,arc=fixture(d,60,side);_,fs,_,_=integrity.reconstruct_compare(g,D,[1],d,'TEST',arc,D,D+DAY);b,t=aggregate(g,D,1);r=row_for(g,side);f=fs[1];z=c.pair_features(c.structure_context(b,t,align(t,f,1)),r,f);self.assertEqual(z['flow_status'],'OK');self.assertEqual(z['p_volume_div'],1.);self.assertEqual(z['p_weak_i2_volume'],1.)
                f2=f.iloc[:25];z2=c.pair_features(c.structure_context(b[:25],t[:25],align(t[:25],f2,1)),r,f2);self.assertEqual(z.keys(),z2.keys());
                for k in z:
                    if k=='flow_status':self.assertEqual(z[k],z2[k])
                    else:np.testing.assert_allclose(z[k],z2[k],equal_nan=True)
    def test_fixed_cohort_and_censor(self):
        with tempfile.TemporaryDirectory() as d:
            g,_=fixture(d,60);r=row_for(g);e=pd.DataFrame([r]);q=r.copy();q.pair_id='later';q.h2_ms+=60000;q.close_ms+=60000;e=pd.concat([e,pd.DataFrame([q])],ignore_index=True);f=c.cohort_flags(e);self.assertEqual(f.cohort_ALL.tolist(),[True,False]);self.assertEqual(a.classify_rows(f,5,D,int(r.entry_ms)+5*60000).iloc[0],'GOOD_LOW_ADVERSE');self.assertEqual(a.classify_rows(f,5,D,int(r.entry_ms)+5*60000-1).iloc[0],'CENSORED')
    def test_chart_pre_and_post_dual(self):
        with tempfile.TemporaryDirectory() as d:
            g,arc=fixture(d,90);_,fs,_,_=integrity.reconstruct_compare(g,D,[1],d,'TEST',arc,D,D+DAY);b,t=aggregate(g,D,1);r=row_for(g)
            fig,_,x,levels,marks,p=chart(b,t,r,fs[1],False,80,30,24);self.assertEqual(x.close_ms.max(),r.close_ms);self.assertTrue(p.empty);self.assertTrue(levels.empty or levels.observed_ms.le(r.close_ms).all());fig.to_json()
            fig,_,x,_,_,p=chart(b,t,r,fs[1],True,80,30,24);self.assertEqual(len(x),55);fig.to_json()
    def test_matrix_yes_no_unknown(self):
        r=dict(symbol='A',tf=1,direction='SHORT',close_ms=D+60000,entry_ms=D+120000,**{k:True for k in a.COHORTS},mfe_5=2.,mae_5=.1,return_5=1.,mfe_atr_5=2.,mae_atr_5=.1,return_atr_5=1.,**{k:np.nan for k in c.PATTERNS});e=pd.DataFrame([dict(r,p_cvd_div=1.),dict(r,p_cvd_div=0.,return_5=-1.,return_atr_5=-1.),r]);s=dict(horizons=[5],calibration_end_ms=D,development_end_ms=D+DAY//2,end_ms=D+DAY);m=a.matrix(e,s,'P',D,D+DAY);z=m[(m.profile=='ALL')&(m.pattern=='p_cvd_div')].set_index('bucket');self.assertEqual(z.loc['YES','good_rate_pct'],100.);self.assertEqual(z.loc['NO','good_rate_pct'],0.);self.assertEqual(z.loc['YES','good_lift_pp'],50.);self.assertTrue(np.isnan(z.loc['UNKNOWN','good_lift_pp']))
    def test_runner_resume(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);raw=root/'raw';g,arc=fixture(raw);ds=root/'data';ds.mkdir();np.savez_compressed(ds/'TEST.npz',values=g,origin_ms=np.int64(D));h=digest(ds/'TEST.npz');(ds/'TEST.json').write_text(json.dumps(dict(symbol='TEST',sha256=h)));(ds/'plan.json').write_text(json.dumps(dict(origin_ms=D,end_ms=D+DAY)))
            par=root/'parent';(par/'events').mkdir(parents=True);e=par/'events/TEST.csv.gz';r=row_for(g).drop(['h2_vs_h1_volume','impulse2_vs_impulse1_volume']);pd.DataFrame([r]).to_csv(e,index=False);old=digest(e);s=dict(phase='COMPLETE',version='UQ_FEATURES_V1',dataset=str(ds),dataset_sha256='x',symbols=['TEST'],tfs=[1],horizons=[5],formation_pairs=1,source_hashes={'TEST':h},file_hashes={'events/TEST.csv.gz':old},calibration_end_ms=D,development_end_ms=D+DAY//2,end_ms=D+DAY);(par/'summary.json').write_text(json.dumps(s));vr=root/'vol';vp=vr/'features/parent/TEST.csv.gz';vp.parent.mkdir(parents=True);vol.build_features(pd.DataFrame([r]),g,D).to_csv(vp,index=False);(vr/'summary.json').write_text(json.dumps(dict(version=vol.VERSION,phase='COMPLETE',parents=[dict(name='parent',summary_sha256=digest(par/'summary.json'))],file_hashes={'features/parent/TEST.csv.gz':digest(vp)})));out=root/'out'
            args=([par],raw,vr,out,'2026-11-22','2026-11-22')
            # Isolated synthetic test: emulate sufficient disk even on small CI volume.
            from collections import namedtuple
            usage=namedtuple('usage','total used free')(20*1024**3,0,20*1024**3)
            with patch('shutil.disk_usage',return_value=usage),patch.object(a,'matrix',side_effect=RuntimeError('interrupt')):
                with self.assertRaisesRegex(RuntimeError,'interrupt'):a.run_audit(*args)
            with patch('shutil.disk_usage',return_value=usage),patch.object(integrity,'reconstruct_compare',side_effect=AssertionError('recomputed')):m=a.run_audit(*args)
            self.assertEqual(m['formations'],1);self.assertEqual(m['flow_ok'],1);self.assertEqual(digest(e),old);self.assertFalse((out/'RUNNING').exists());self.assertGreater(m['matrix_rows'],0)
if __name__=='__main__':unittest.main()

import unittest
import numpy as np
import pandas as pd
from dashboard.views.quant_features_ranking_v168c4 import (
    net_return,build_ranking,sorted_ranking,case_metrics,detailed_ranking,account_metrics,KEY)
from dashboard.views.quant_features_cases_v162 import economic_fields,cases_for_row
from engine.live.data.quant_features_confluence_audit_v16 import classify_rows, matrix
from engine.live.data.quant_features_tp_sl_v163 import prepare, levels_for, execute

M=60000

def fixture():
    # Two disjoint time splits. Each has one good but modest return, one mixed larger return,
    # one adverse, one no-follow-through, and one censored.
    rows=[]
    for start in [0,100*M]:
        for i,(ret,mfe,mae,mae_atr) in enumerate([(0.4,0.8,0.1,.3),(2.,2.7,.39,1.8),(-.6,.2,.9,2.),(0.,.1,.1,.3),(np.nan,np.nan,np.nan,np.nan)]):
            d=dict(symbol=f'S{i}',pair_id=f'P{start}_{i}',tf=3,direction='LONG',close_ms=start+(i+1)*M,entry_ms=start+(i+2)*M,
                   flow_status='OK',return_5=ret,mfe_5=mfe,mae_5=mae,return_atr_5=ret*5,mfe_atr_5=mfe*5,mae_atr_5=mae_atr)
            from engine.live.data.quant_features_confluence_audit_v16 import COHORTS
            from engine.live.data.quant_features_confluence_v16 import PATTERNS
            d.update({x:True for x in COHORTS});d.update({x:np.nan for x in PATTERNS});d['p_exhaustion_24']=float(i in (0,1,4));d['p_cvd_div']=float(i in (0,2));rows.append(d)
    e=pd.DataFrame(rows);p=dict(calibration_end_ms=0,development_end_ms=100*M,end_ms=200*M,horizons=[5],dataset='test',source_hashes={});m=dict(start_ms=0,end_ms=200*M)
    mat=matrix(e,p,'test',0,200*M);mat=mat[mat.profile.eq('ALL') & mat.pattern.isin(['p_exhaustion_24','p_cvd_div'])]
    return e,p,m,mat

class RankingTests(unittest.TestCase):
    def test_cost_model_long_short(self):
        self.assertAlmostEqual(net_return(2.,'LONG',4,1),1.899)
        self.assertAlmostEqual(net_return(2.,'SHORT',4,1),1.901)
        self.assertAlmostEqual(net_return(-2.,'SHORT',4,1),-2.101)

    def test_global_rank_and_reconciliation(self):
        e,p,m,mat=fixture();r=build_ranking(mat)
        z=sorted_ranking(r,'net_mean','both',2,2,1)
        self.assertEqual(z.iloc[0].pattern,'p_exhaustion_24')
        self.assertEqual(z.iloc[0].n_dev,2)
        self.assertAlmostEqual(z.iloc[0].net_mean_check,net_return(1.2,'LONG',4,1))
        c=cases_for_row(e,z.iloc[0],m,p,['check'],'YES',classify_rows)
        self.assertEqual(len(c),3);self.assertEqual(c.outcome.eq('CENSORED').sum(),1)
        self.assertEqual(c.outcome.eq('MIXED').sum(),1)

    def test_absent_group_and_sample(self):
        e,p,m,mat=fixture();r=build_ranking(mat,bucket='NO')
        z=sorted_ranking(r,'net_mean','both',2,2,1)
        self.assertEqual(len(z),2)
        self.assertEqual(len(sorted_ranking(r,'net_mean','both',3,2,1)),0)
        self.assertEqual(len(sorted_ranking(r,'net_mean','both',2,2,1,positive_both=True)),1)

    def test_weaker_period_lower_metric(self):
        _,_,_,mat=fixture();r=build_ranking(mat)
        r['mae_median_pct_dev']=[.1,.2];r['mae_median_pct_check']=[.9,.3]
        z=sorted_ranking(r,'mae_median_pct','both',1,1,1)
        self.assertAlmostEqual(z.iloc[0].score,.3)
        r.loc[0,'net_mean_check']=np.nan
        self.assertEqual(len(sorted_ranking(r,'net_mean','both',1,1,1)),1)

    def test_mixed_positive_and_censored(self):
        e,p,m,mat=fixture();r=build_ranking(mat)
        c=cases_for_row(e,r[r.pattern.eq('p_exhaustion_24')].iloc[0],m,p,['check'],'YES',classify_rows)
        z=economic_fields(c,5)
        self.assertEqual(z[z.outcome.eq('MIXED')].economic_result.iloc[0],'Positivo neto')
        self.assertTrue(z[z.outcome.eq('CENSORED')].net_est_pct.isna().all())
        self.assertAlmostEqual(z[z.outcome.eq('MIXED')].mae_atr_5.iloc[0],1.8)

    def test_detailed_and_account_native(self):
        e,p,m,mat=fixture();r=build_ranking(mat)
        calls=[]
        def replay(dataset,hashes,cases,h,step,end):
            calls.append(len(cases));g=np.tile([100.,101.,99.5,100.5],(200,1))
            return prepare(cases,h,levels_for(step),lambda sym:(g,0,np.ones(len(g),bool)),end)
        z=detailed_ranking(r,e,m,p,classify_rows,4,1,replay,(4.,2.,1,'Sorteo fijo 42',True))
        self.assertEqual(calls,[6]) # union of two overlapping patterns in two periods
        a=z[z.pattern.eq('p_exhaustion_24')].iloc[0]
        self.assertEqual(a.net_win_dev,100);self.assertTrue(np.isnan(a.pf_net_dev))
        self.assertEqual(a.account_replayed_check,2);self.assertEqual(a.account_trades_check,1)
        self.assertEqual(a.account_excluded_check,0)
        self.assertAlmostEqual(a.account_return_check,net_return(.5,'LONG',4,1))

    def test_detailed_scope_guard(self):
        e,p,m,mat=fixture();r=build_ranking(mat);r.loc[0,'tf']=5
        with self.assertRaises(ValueError):detailed_ranking(r,e,m,p,classify_rows,4,1)

if __name__=='__main__':unittest.main()

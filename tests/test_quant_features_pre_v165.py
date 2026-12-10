import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_pre_v165 import compare,join_pre,IDENTITY

class PreComparison(unittest.TestCase):
    def setUp(self):
        self.cases=pd.DataFrame(dict(symbol=['X']*6,pair_id=list('abcdef'),direction=['LONG']*6,
            close_ms=range(6),entry_ms=range(1,7),periodo=['dev']*4+['check']*2,
            rsi_h1=[11,10,10,np.nan,8,15],p_cvd_div=[1,0,0,np.nan,0,0],future=[0]*6))
        self.trades=self.cases[IDENTITY].assign(neto_pct=[2,-1,0,4,-1,2])
    def test_alignment_and_allowed_features(self):
        out=join_pre(self.trades,self.cases.iloc[::-1],['p_cvd_div'])
        self.assertEqual(out.iloc[0].rsi_h1,11)
        self.assertNotIn('future',out)
        with self.assertRaises(ValueError):
            join_pre(self.trades,self.cases.iloc[1:],[])
        with self.assertRaises(ValueError):
            join_pre(self.trades,pd.concat([self.cases,self.cases]),[])
    def test_missing_neutral_and_periods(self):
        z=join_pre(self.trades,self.cases,['p_cvd_div'])
        b,n=compare(z,['p_cvd_div'])
        row=b[b.periodo.eq('dev')&b.patron.eq('p_cvd_div')].iloc[0]
        self.assertEqual((row.con,row.sin,row.desconocido,row.dif_positivos_pp),(1,2,1,100))
        row=n[n.periodo.eq('dev')].iloc[0]
        self.assertEqual((row.ganadoras,row.perdedoras,row.neutras_con_dato,row.sin_dato),(1,1,1,1))
        self.assertEqual(row.prob_mayor_en_ganadora_pct,100)
        row=b[b.periodo.eq('check')&b.patron.eq('p_cvd_div')].iloc[0]
        self.assertTrue(pd.isna(row.dif_positivos_pp))
    def test_ties_and_fixed_extreme(self):
        f=self.cases.assign(rsi_h1=10, direction='SHORT')
        t=self.trades.assign(direction='SHORT')
        b,n=compare(join_pre(t,f,[]),[])
        self.assertEqual(n.prob_mayor_en_ganadora_pct.tolist(),[50,50])
        self.assertEqual(b.con.tolist(),[0,0])

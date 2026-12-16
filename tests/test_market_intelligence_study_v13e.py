import unittest
import pandas as pd
from engine.live.data.event_study_v13e import evaluate,summarize,MIN
from engine.live.data.event_performance_v13e import measure

class StudyTests(unittest.TestCase):
    def setUp(self):
        self.t=1797033600000
        self.b=pd.DataFrame([dict(close_ms=self.t+i*MIN,open=100.,high=103.,low=98.,close=101.) for i in range(1,250)])
        self.e=dict(event_id='a',tf='5m',side='BULLISH',evidence='CVD',origin='RECONSTRUCTED',available_ms=self.t,confirmation_ms=self.t,pivot1_ms=self.t-5*MIN,pivot2_ms=self.t-2*MIN)
    def test_parity_cost(self):
        d=evaluate(self.b,[self.e]);r=measure(self.b,self.e,self.b.close_ms.max())
        self.assertEqual(len(d),7)
        for i,x in enumerate(r['rows']):
            self.assertAlmostEqual(d.iloc[i].return_pct,x['return_pct']);self.assertAlmostEqual(d.iloc[i].net_normal_pct,.9);self.assertAlmostEqual(d.iloc[i].net_stress_pct,.7)
    def test_pending_not_loss(self):
        d=evaluate(self.b,[self.e],asof_ms=self.t+7*MIN);s=summarize(d,['horizon_min']);self.assertEqual(s.valid.sum(),1);self.assertEqual(s.pending.sum(),6);self.assertTrue(pd.isna(s.iloc[-1].mean_net_normal_pct))
    def test_gap_excluded(self):
        d=evaluate(self.b[self.b.close_ms!=self.t+3*MIN],[self.e]);self.assertTrue((d.state=='MISSING_DATA').all());self.assertEqual(summarize(d,['horizon_min']).valid.sum(),0)
    def test_short_and_groups(self):
        d=evaluate(self.b,[self.e,dict(self.e,event_id='b',side='BEARISH')]);s=summarize(d,['horizon_min']);self.assertTrue((s.events==2).all());self.assertAlmostEqual(s.iloc[0].mean_return_pct,0);self.assertAlmostEqual(s.iloc[0].win_normal_pct,50)

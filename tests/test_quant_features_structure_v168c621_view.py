import unittest
import json
import pandas as pd
from test_quant_features_structure_v168c62 import fixture
from engine.live.data.quant_features_structure_v168c62 import M,scan_level,pre_arrays
from dashboard.views.quant_features_structure_v168c62_view import chart,sequence_metrics

class VisualAudit(unittest.TestCase):
    def setUp(self):
        self.g,self.l=fixture();self.r=pd.Series(scan_level(self.g,0,self.l,pre_arrays(self.g),0,65*M,len(self.g)*M)[3]);self.a=pd.DataFrame([self.l])
    def test_metrics(self):
        m=sequence_metrics(self.r);t=json.loads(self.r.touch_times);e=json.loads(self.r.excursion_pct)
        self.assertEqual(m['sequence_minutes'],(t[-1]-t[0])/M);self.assertAlmostEqual(m['last_excursion_pct'],e[-1]);self.assertGreater(m['last_vs_band'],0)
    def test_focus_and_no_post(self):
        fig=chart(self.g,0,self.r,self.a,1,60,15,False,False,False)
        self.assertEqual(len(fig.layout.shapes),2) # one band and one decision line
        self.assertNotIn('RSI6',[x.name for x in fig.data]);self.assertNotIn('Volumen',[x.name for x in fig.data]);self.assertEqual(pd.Timestamp(fig.data[0].x[-1]).value//1000000,self.r.close_ms)
        contacts=next(x for x in fig.data if x.name.startswith('Contactos'));self.assertEqual(len(contacts.x),4)
        for t,y in zip(contacts.x,contacts.y):
            k=pd.Timestamp(t).value//1000000//M-1;self.assertLessEqual(self.g[k,2],y);self.assertGreaterEqual(self.g[k,1],y)
        self.assertEqual(sum(x.name.startswith('Retrocesos') for x in fig.data),3)
    def test_future_level_rejected(self):
        bad=self.a.copy();bad['known_ms']=self.r.close_ms+M
        with self.assertRaises(ValueError):chart(self.g,0,self.r,bad,1,60,15,False)

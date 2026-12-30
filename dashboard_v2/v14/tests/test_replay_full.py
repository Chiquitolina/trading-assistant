import unittest
from v14.validate import P
from streamlit.testing.v1 import AppTest

class ExplorerTests(unittest.TestCase):
    def test_views(self):
        for title,folder in [('Panel original','results'),('Activos restantes','rest'),('Universo completo','full')]:
            if not (P/folder/'summary.json').exists(): continue
            with self.subTest(universe=title):
                app=AppTest.from_file(str(P.parent/'pages/v14_validation.py'),default_timeout=90).run()
                app.radio[0].set_value(title).run()
                for mode in ['Comparación','Modelos','Estabilidad','Inspector','Replay causal','Auditoría']:
                    app.radio[1].set_value(mode).run()
                    self.assertEqual(len(app.exception),0,mode)
                    if mode in ['Comparación','Modelos','Estabilidad','Inspector']:
                        app.radio[2].set_value(60).run()
                        self.assertEqual(len(app.exception),0,mode)
                    if mode=='Replay causal' and app.dataframe:
                        d=app.dataframe[0].value
                        self.assertFalse({'label_available_at','range_pct','signed_ret','return_pct'} & set(d.columns))
                        self.assertTrue(d.available_at.is_monotonic_decreasing)

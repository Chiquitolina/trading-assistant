"""Optional Streamlit AppTest suite; run in deployed dependency environment."""
import importlib.util
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
AVAILABLE=all(importlib.util.find_spec(m) is not None for m in ['streamlit','plotly'])
@unittest.skipUnless(AVAILABLE,'Streamlit/Plotly no instalados')
class UI(unittest.TestCase):
    def test_pages(self):
        from streamlit.testing.v1 import AppTest
        for p in sorted((ROOT/'pages').glob('*.py')):
            with self.subTest(page=p.name):
                a=AppTest.from_file(str(p),default_timeout=90).run()
                self.assertEqual(len(a.exception),0,[e.message for e in a.exception])
    def test_navigation(self):
        from streamlit.testing.v1 import AppTest
        a=AppTest.from_file(str(ROOT/'app.py'),default_timeout=90).run()
        self.assertEqual(len(a.exception),0,[e.message for e in a.exception])

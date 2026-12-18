import unittest
import pandas as pd
from .interaction import detect
class TestInteraction(unittest.TestCase):
    def test_prefix(self):
        f=[(i*10**9,10002,{10000:10+i}) for i in range(8)];t=pd.DataFrame([(4*10**9,10000,-2)],columns=['ns','price','delta']);a=detect(f,t,[],min_age=2);b=detect(f[:5],t,[],min_age=2);self.assertEqual(a[a.signal_ns<=4e9].values.tolist(),b.values.tolist());self.assertIn('ABSORPTION_PROXY',a.stage.values)

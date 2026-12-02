import tempfile, unittest
from pathlib import Path
import numpy as np
from engine.live.data.rsi_market_history_v351 import make_plan, save_symbol, atomic_json, STEP
from engine.live.data.rsi_extreme_short_audit_v1 import run
from dashboard.views.rsi_extreme_short_view import read_run, join_policy, checked_grid, make_chart

class VisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.root=Path(cls.tmp.name)
        cls.plan=make_plan('2020-01-01','2020-01-02',['BTCUSDT','TAOUSDT'])
        atomic_json(cls.root/'plan.json',cls.plan)
        grid=np.tile(np.array([99.,99.01,98.99,99.,1.,99.,90.]),(2880,1))
        grid[1440:1443,:4]=[[99,100.01,98.99,100],[100,100.11,99.99,100.1],[100.1,101.01,100.09,101]]
        grid[1440:1443,6]=[97.5,96.8,97.3]; grid[1443,:4]=[101,101.01,99.9,100]; grid[1443,6]=94
        for s in cls.plan['symbols']: save_symbol(cls.root,cls.plan,s,grid,[],[])
        cls.path=cls.root/'out'; run(cls.root,cls.path)
        cls.summary,cls.plan,cls.signals=read_run(cls.path,cls.root)
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def test_read_counts(self): self.assertEqual(len(self.signals),6)
    def get(self,n=0):
        p=self.summary['policies'][n]; df=join_policy(self.path,self.signals,self.summary,p)
        return p,df
    def test_slot(self):
        for n in range(4):
            p,df=self.get(n); self.assertEqual(set(df.slot),{'SELECTED','SLOT_BLOCKED'})
    def test_blind_chart(self):
        p,df=self.get(0); e=df.iloc[0].to_dict(); grid=checked_grid(self.root,self.plan,e)
        fig=make_chart(grid,self.plan,e,self.signals,p,self.summary['rules'],20,15,False)
        self.assertNotIn('LIMIT',[t.name for t in fig.data]); self.assertNotIn('FORMATION',[t.name for t in fig.data])
        self.assertEqual(max(fig.data[0].x).timestamp()*1000,e['close_ms'])
    def test_post_chart(self):
        p,df=self.get(1); e=df.iloc[0].to_dict(); grid=checked_grid(self.root,self.plan,e)
        fig=make_chart(grid,self.plan,e,self.signals,p,self.summary['rules'],20,15,True)
        self.assertIn('LIMIT',[t.name for t in fig.data]); self.assertIn('REJECTION',[t.name for t in fig.data]); self.assertGreater(max(fig.data[0].x).timestamp()*1000,e['close_ms'])
    def test_wrong_signal(self):
        p,df=self.get(); e=df.iloc[0].to_dict(); e['rsi']=1
        with self.assertRaises(ValueError): checked_grid(self.root,self.plan,e)
    def test_wrong_hash(self):
        import json
        file=self.path/'summary.json'; orig=file.read_text(); wrong=json.loads(orig); wrong['dataset_sha256']='bad'; file.write_text(json.dumps(wrong))
        try:
            with self.assertRaises(ValueError): read_run(self.path,self.root)
        finally: file.write_text(orig)
if __name__=='__main__': unittest.main()

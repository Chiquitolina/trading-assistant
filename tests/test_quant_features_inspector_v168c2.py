import ast,hashlib,json,tempfile,unittest
from pathlib import Path
import pandas as pd
from dashboard.views import quant_features_inspector_v168c2 as i

ROW={'symbol':'BTCUSDT','pair_id':'p','tf':3,'direction':'LONG','close_ms':600000,'entry_ms':660000,'p_exhaustion_24':1,'rsi_h1':12.5}

class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def make(self,name,d,rows=None):
        p=self.root/name;p.mkdir();d=dict(d,phase='COMPLETE')
        if rows is not None:
            f=p/i.FILES[d['version']];pd.DataFrame(rows).to_csv(f,index=False,compression='gzip');d['file_hashes']={f.name:i.sha(f)}
        (p/'summary.json').write_text(json.dumps(d));return p,d,i.sha(p/'summary.json')
    def chain(self,rows=None):
        p,a,ah=self.make('a',dict(version=i.A,source='/old/v16',source_sha256='root',parent='/old/p',parent_sha256='parent'))
        c,cm,ch=self.make('c',dict(version=i.C,source='/old/a',source_sha256=ah,dataset_sha256='dataset'))
        return self.make('c1',dict(version=i.C1,source='/old/c',source_sha256=ch,dataset_sha256='dataset'),rows)
    def sample(self,**changes):return dict(ROW,context_asof_ms=600000,structure_asof_ms=600000,hllx_asof_ms=600000,context_close_15m=540000,hllx_room_fav_pct=1.2,**changes)
    def test_chain_and_match(self):
        p,d,_=self.chain([self.sample()]);i.ancestry(p,d,'v16','root','p','parent','dataset');self.assertEqual(i.snapshot(p,d,ROW)['hllx_room_fav_pct'],1.2)
        self.assertIsNone(i.snapshot(p,d,dict(ROW,entry_ms=660001)))
        with self.assertRaises(ValueError):i.ancestry(p,d,'v16','wrong','p','parent','dataset')
    def test_future_rejected(self):
        r=self.sample();r['context_close_15m']=600001;p,d,_=self.chain([r])
        with self.assertRaisesRegex(ValueError,'Tiempo futuro'):i.snapshot(p,d,ROW)
    def test_duplicate_rejected(self):
        p,d,_=self.chain([self.sample(),self.sample()]);
        with self.assertRaises(ValueError):i.snapshot(p,d,ROW)
    def test_hash_rejected(self):
        p,d,_=self.chain([self.sample()]);(p/i.FILES[i.C1]).write_bytes(b'altered')
        with self.assertRaisesRegex(ValueError,'Hash'):i.snapshot(p,d,ROW)
    def test_missing_not_zero_and_pre_no_outcome(self):
        specs=i.card_specs(dict(ROW,neto_pct=99999),dict(self.sample(),decision='Ejecutada',neto_pct=99999));self.assertNotIn('99999',str(specs));self.assertEqual(i.value({},'missing','pct'),'Sin dato');self.assertEqual(i.value({'v':0},'v','flag'),'No');self.assertEqual(i.value({'v':float('nan')},'v','flag'),'Sin dato')
    def test_direct_view_hook(self):
        p=Path(__file__).resolve().parents[1]/'dashboard/views/quant_features_confluence_v16_view.py'
        text=p.read_text(encoding='utf-8');tree=ast.parse(text)
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='render_chart')
        hook=[n for n in fn.body if isinstance(n,ast.If) and 'render_uq_inspector(' in ast.unparse(n.test)]
        self.assertEqual(len(hook),1)
        row=next(n for n in fn.body if isinstance(n,ast.Assign) and ast.unparse(n.value)=='matches.iloc[0]')
        self.assertGreater(hook[0].lineno,row.lineno)
        self.assertTrue(any(isinstance(n,ast.Return) for n in hook[0].body))
        self.assertIn('footprint_panel(',ast.unparse(fn));self.assertIn('overlay_trade(',ast.unparse(fn))
        self.assertEqual(text.count('# UQ_INSPECTOR_V168C2_HOOK'),1)

if __name__=='__main__':unittest.main()

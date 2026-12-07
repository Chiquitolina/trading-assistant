import json, tempfile, unittest, sqlite3
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from engine.live.data import quant_features_recovery_v11 as r
from engine.live.data import quant_features_audit_v1 as v
from engine.live.data.rsi_market_history_v351 import save_symbol,make_plan
from engine.live.data.rsi_pump_divergence_v2 import wilder

class RecoveryTests(unittest.TestCase):
    def test_full_recovery_resume_and_equivalence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);d=root/'data';d.mkdir();src=root/'original';out=root/'recovered';p=make_plan('2026-01-01','2026-01-07',['BTCUSDT','SOLUSDT']);(d/'plan.json').write_text(json.dumps(p))
            for j,s in enumerate(p['symbols']):
                rng=np.random.default_rng(j+12);c=100*np.exp(np.cumsum(rng.normal(0,.003,7*1440)));o=np.r_[c[0],c[:-1]];q=100+rng.random(len(c))*10;b=np.column_stack([o,np.maximum(o,c)*1.001,np.minimum(o,c)*.999,c,q,q*c,wilder(c)])
                save_symbol(d,p,s,b,[],[])
            original=v.run(d,src,tfs=(5,),cfg=r.Config(min_cal=100));(src/'summary.json').unlink();(src/'RUNNING').touch()
            before={str(x):r.sha(x) for x in src.rglob('*') if x.is_file()}
            r.recover(src,out,plan_only=True,min_free_gib=0);self.assertFalse(out.exists())
            fn=r.metadata
            def fail(*args):
                if args[2]=='SOLUSDT':raise RuntimeError('simulated interruption')
                return fn(*args)
            with patch.object(r,'metadata',side_effect=fail):
                with self.assertRaisesRegex(RuntimeError,'simulated interruption'):r.recover(src,out,min_free_gib=0)
            with sqlite3.connect(out/'.recovery.sqlite3') as db:self.assertEqual(db.execute('SELECT symbol FROM done').fetchall(),[('BTCUSDT',)])
            with patch.object(r,'metadata',wraps=fn) as spy:
                result=r.recover(src,out,min_free_gib=0);self.assertEqual(spy.call_count,1)
            self.assertEqual(result['matrix_comparison']['status'],'MATCH');self.assertEqual(result['dataset_sha256'],original['dataset_sha256']);self.assertFalse((out/'RUNNING').exists())
            for name in ('matrix','coverage','calibration','legacy_full','top_return','top_balanced'):
                a,b=src/(name+'.csv'),out/(name+'.csv')
                if not a.read_text().strip():self.assertEqual(a.read_text(),b.read_text());continue
                pd.testing.assert_frame_equal(pd.read_csv(a),pd.read_csv(b),check_dtype=False,rtol=1e-12,atol=1e-12)
            self.assertEqual(before,{str(x):r.sha(x) for x in src.rglob('*') if x.is_file()})
            with self.assertRaises(FileExistsError):r.recover(src,out,min_free_gib=0)
    def test_symbol_transaction(self):
        db=sqlite3.connect(':memory:');r.init_db(db);st=v.Stats();st.n=1
        with self.assertRaises(TypeError):r.store(db,'A',({('ok',):st},{(object(),):st}),('x',[],[]))
        self.assertEqual(db.execute('SELECT count(*) FROM parts').fetchone()[0],0)
        self.assertEqual(db.execute('SELECT count(*) FROM done').fetchone()[0],0)
    def test_matrix_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'matrix.csv';f=pd.DataFrame([dict(zip(r.KEYS,['IMPULSE','LONG',1,'IMPULSE','M0',2,'BASE',5]),dev_selected=5)]);f.to_csv(path,index=False);self.assertEqual(r.compare_matrix(path,f)['status'],'MATCH');f.loc[0,'dev_selected']=6;self.assertEqual(r.compare_matrix(path,f)['status'],'DIFFERENT')
if __name__=='__main__':unittest.main()

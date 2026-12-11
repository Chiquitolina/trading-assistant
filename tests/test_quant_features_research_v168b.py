import unittest
import tempfile
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_research_v168b as b


def frame():
    rows=[]
    for period,start in [('dev',0),('check',20)]:
        for i in range(60):
            stamp=(start+i//10)*86400000+(i%10)*60000*10
            x=i%2
            rows.append(dict(symbol='BTCUSDT',pair_id=f'{period}{i}',periodo=period,direction='LONG',tf=3,close_ms=stamp,entry_ms=stamp,capital_libre_ms=stamp+60000,resultado='Tiempo',neto_pct=1. if x else -.5,h2_vs_h1_volume=2. if x else .5,valley_delta_pct=20. if x else -20.,p_delta_div=x,p_footprint_edge_div=x))
    return pd.DataFrame(rows)

class ResearchTests(unittest.TestCase):
    def test_unknown_and_leak(self):
        f=pd.DataFrame({'p_delta_div':[1,0,np.nan,2]})
        m,k=b.mask(f,[('p_delta_div','==',0)])
        self.assertEqual(m.tolist(),[False,True,False,False]);self.assertEqual(k.tolist(),[True,True,False,False])
        with self.assertRaises(ValueError):b.mask(f,[('neto_pct','>=',1)])
    def test_frozen_check_invariant(self):
        f=frame();d,r,frozen=b.research(f,1,20,5,3,4)
        self.assertGreater(len(d),0);self.assertTrue(any(n.startswith('r_') for n,_ in frozen))
        g=f.copy();g.loc[g.periodo.eq('check'),'neto_pct']=-50;g.loc[g.periodo.eq('check'),'h2_vs_h1_volume']=999
        _,_,other=b.research(g,1,20,5,3,4);self.assertEqual(frozen,other)
    def test_small_sample(self):
        f=frame();f=f.loc[~f.periodo.eq('dev')|f.index.isin(range(16))];d,r,frozen=b.research(f,1,20,5,3,4)
        self.assertEqual(len(d),0);self.assertFalse(any(n.startswith('r_') for n,_ in frozen));self.assertEqual(len(r),12)
    def test_native_matrix(self):
        from engine.live.data.quant_features_intelligence_v168 import sha
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'src';parent=root/'parent';ds=root/'ds';out=root/'out'
            for p in (src,parent,ds,out):p.mkdir()
            def dump(p,x):p.write_text(json.dumps(x))
            t=60000;plan={'origin_ms':0,'end_ms':100*t};dump(ds/'plan.json',plan)
            v=np.full((100,7),100.);v[:,1]=101.;v[:,2]=99.;v[:,4:]=1.
            np.savez(ds/'BTCUSDT.npz',values=v,origin_ms=0);h=sha(ds/'BTCUSDT.npz');dump(ds/'BTCUSDT.json',{'symbol':'BTCUSDT','sha256':h})
            hashes={'BTCUSDT':h};dh=hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()
            dump(parent/'summary.json',dict(dataset=str(ds),dataset_sha256=dh,source_hashes=hashes,development_end_ms=50*t,end_ms=100*t));dump(src/'summary.json',dict(end_ms=100*t))
            a=dict(source=str(src),parent=str(parent),source_sha256=sha(src/'summary.json'),parent_sha256=sha(parent/'summary.json'),config=dict(tp=4.,sl=2.,fee=4.,slip=1.))
            f=pd.DataFrame([dict(symbol='BTCUSDT',pair_id=str(i),periodo=p,direction='LONG',close_ms=i*t,entry_ms=i*t,h2_vs_h1_volume=2.,valley_delta_pct=10.) for i,p in [(3,'dev'),(60,'check'),(99,'check')]])
            r=b.matrix(a,f,1,out,.5,[1,3],1,5,2)
            self.assertEqual(r['common_cases'],2);self.assertEqual(r['excluded'],1);self.assertEqual(r['matrix_rows'],606);self.assertEqual(r['dev_winners'],0)
            self.assertEqual(len(pd.read_csv(out/'matrix_frozen.csv')),6)
            grid=pd.read_csv(out/'matrix_dev.csv');self.assertEqual(len(grid[grid.exit_mode.eq('TIME_ONLY')]),6);self.assertTrue(grid.loc[grid.exit_mode.eq('TIME_ONLY'),'TP'].eq(0).all())
    def test_dictionary_alias(self):
        d=b.dictionary().set_index('feature');self.assertEqual(d.loc['cvd_progress_pct_24','alias'],'aligned_price_progress_pct_24');self.assertEqual(d.loc['cvd_prior_pivots_24','alias'],'prior_price_pivots_24')

if __name__=='__main__':unittest.main()

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd
from engine.live.data import quant_features_intelligence_v168 as q


class IntelligenceTests(unittest.TestCase):
    def test_allowlist(self):
        self.assertEqual(len(q.PATTERNS),44)
        self.assertFalse(any(c.startswith(('mfe','mae','return','neto','outcome')) for c in [*q.NUMERIC,*q.BINARY]))

    def test_unknown_and_population(self):
        f=pd.DataFrame({'periodo':['dev']*4,'decision':['Ejecutada','Ejecutada','Sin cupo o saldo','Sin cupo o saldo'],'neto_pct':[1,-1,2,0],'p_cvd_div':[1,0,np.nan,1],'rsi_h1':[20,10,30,5]})
        out=q.measure(f,1)
        r=out[(out.population=='all')&(out.feature=='p_cvd_div')].iloc[0]
        self.assertEqual((r.known,r.unknown,r.neutral_known,r.yes_n,r.no_n),(3,1,1,2,1))
        r=out[(out.population=='executed')&(out.feature=='rsi_h1')].iloc[0]
        self.assertEqual(r.auc_win_higher,1.)

    def test_rsi_restoration(self):
        f=pd.DataFrame([dict(symbol='BTCUSDT',pair_id='a',direction='LONG',tf=3,close_ms=180000,entry_ms=180000)])
        e=f.assign(stage='FORMATION',rsi_h1=12.,rsi_h2=16.,delta_rsi=4.)
        self.assertEqual(q.restore_rsi(f,e).rsi_h1.iloc[0],12.)
        with self.assertRaises(ValueError): q.restore_rsi(f,e.iloc[:0])

    def test_end_to_end_native_replay(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); ds=root/'dataset'; pr=root/'parent'; run=root/'confluence'; out=root/'result'
            for x in (ds,pr,run): x.mkdir()
            def dump(p,v): p.write_text(json.dumps(v))
            t=60000; plan={'origin_ms':0,'end_ms':100*t}; dump(ds/'plan.json',plan)
            values=np.full((100,7),100.,dtype=np.float64)
            values[:,1]=101.;values[:,2]=99.;values[:,4:]=1.
            np.savez(ds/'BTCUSDT.npz',values=values,origin_ms=0)
            h=q.sha(ds/'BTCUSDT.npz'); dump(ds/'BTCUSDT.json',{'symbol':'BTCUSDT','sha256':h})
            hashes={'BTCUSDT':h}; dh=hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()
            pm={'dataset':str(ds),'dataset_sha256':dh,'source_hashes':hashes,'tfs':[3],'calibration_end_ms':0,'development_end_ms':50*t,'end_ms':100*t,'file_hashes':{}}
            dump(pr/'summary.json',pm)
            rel='cases/parent/BTCUSDT.csv.gz'; path=run/rel;path.parent.mkdir(parents=True)
            rows=[]
            for n,i in enumerate([3,6,60,99]):
                rows.append(dict(symbol='BTCUSDT',pair_id=str(n),direction='LONG',tf=3,close_ms=i*t,entry_ms=i*t,stage='FORMATION',flow_status='OK',rsi_h1=12,rsi_h2=16,delta_rsi=4,p_exhaustion_24=1,**{'cohort_M1>=10':True}))
            pd.DataFrame(rows).to_csv(path,index=False,compression='gzip')
            dump(run/'plan.json',{})
            dump(run/'summary.json',{'version':'UQ_CONFLUENCE_V16','phase':'COMPLETE','plan_sha256':q.sha(run/'plan.json'),'parents':[{'name':'parent','path':str(pr),'summary_sha256':q.sha(pr/'summary.json')}],'dataset_sha256':dh,'symbols':['BTCUSDT'],'start_ms':0,'end_ms':100*t,'file_hashes':{rel:q.sha(path)}})
            a=argparse.Namespace(run=str(run),out=str(out),parent=None,symbols=None,tf=3,side='LONG',cohort='M1>=10',pattern='p_exhaustion_24',candidate=True,flow_ok=False,tp=4.,sl=2.,horizons=[5,10],fee=4.,slip=1.,slots=1,min_group=1)
            q.run(a)
            m=json.loads((out/'summary.json').read_text()); self.assertEqual((m['selected'],m['evaluated'],m['excluded']),(4,3,1))
            tr=pd.read_csv(out/'signals_5m.csv.gz'); self.assertEqual(tr.decision.eq('Ejecutada').sum(),2)
            self.assertFalse((out/'RUNNING').exists())
            self.assertEqual(set(tr.periodo),{'dev','check'})
            with self.assertRaises(FileExistsError): q.run(a)

if __name__=='__main__': unittest.main()

import unittest,tempfile,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import aggregate,scan,excursions,STEP,HORIZONS,HIGHER_HORIZONS
from engine.live.data.rsi_pump_matrix_v22 import profiles,build_matrix,read_inputs,run
from engine.live.data.rsi_pump_divergence_audit_v2 import VERSION,MODE
from dashboard.views.rsi_pump_divergence_view import tf_label,filtered_post
from test_rsi_pump_divergence_v2 import fixture

def frames():
    # two eligible occurrences with same H1; one pre-boundary candidate whose horizon crosses split.
    e=[];q=[]
    for n,(symbol,t,h1,good) in enumerate([('A',20,10,False),('A',25,10,True),('B',59,50,True),('C',75,65,True)]):
        eid=str(n);e.append(dict(event_id=eid,symbol=symbol,tf=3,stage='CONFIRM_1',close_ms=t*STEP,h1_ms=h1*STEP,pump_pct=6,h1_rsi=91,delta_rsi=6,extension_pct=.8,gap_bars=4,pullback_pct=.2,relative_quote_volume=2,confluence_1m_5min=True));q.append(dict(event_id=eid,delay_bars=1,horizon_min=5,entry_open_ms=(t+1)*STEP,status='OK' if good else 'CENSORED',mfe_pct=2 if good else np.nan,mae_pct=.2 if good else np.nan,return_pct=.3 if good else np.nan))
    return pd.DataFrame(e),pd.DataFrame(q)

def profile():return list(profiles((5,),(85,),(5,),(.1,),((2,20),)))

class MatrixTests(unittest.TestCase):
    def test_all_tf_aggregation(self):
        b,_=fixture();g=np.tile(b[0],(3001,1))
        for tf in (30,60,240,1440):
            a,t=aggregate(g,STEP,tf);self.assertEqual(len(a),(len(g)-(tf-1))//tf);self.assertTrue(np.all(t%(tf*STEP)==0))
    def test_higher_warmup(self):
        b,t=fixture();self.assertEqual(scan(b,np.arange(1,len(b)+1)*30*STEP,30),[])
        g=np.vstack([np.tile(b[0],(60,1)),b]);e=scan(g,np.arange(1,len(g)+1)*30*STEP,30);self.assertTrue(any(x['stage']=='FORMATION' for x in e))
    def test_higher_horizon(self):
        b,_=fixture();g=np.tile(b[0],(2000,1));e=excursions(g,0,10*STEP,len(g)*STEP,1,HORIZONS+HIGHER_HORIZONS);self.assertEqual(len(e),12);self.assertEqual(e[-1]['horizon_min'],1440);self.assertEqual(e[-1]['status'],'OK')
    def test_first_anchor_before_censor(self):
        e,q=frames();f=build_matrix(e,q,0,90*STEP,profile(),(5,),1,min_dev=1,min_check=1).iloc[0];self.assertEqual(f.raw_signals,4);self.assertEqual(f.unique_h1,3);self.assertEqual(f.all_evaluable,2);self.assertEqual(f.dev_evaluable,0);self.assertEqual(f.check_evaluable,1);self.assertTrue(f.reference_p01);self.assertFalse(f.dev_rank_eligible)
    def test_metrics_and_split(self):
        e,q=frames();q.loc[q.event_id=='0',['status','mfe_pct','mae_pct','return_pct']]=['OK',1.,.4,.1];f=build_matrix(e,q,0,90*STEP,profile(),(5,),1,min_dev=1,min_check=1).iloc[0];self.assertEqual(f.dev_evaluable,1);self.assertEqual(f.dev_mfe_med,1);self.assertEqual(f.check_mfe_med,2);self.assertEqual(f.dev_hit_target_mae_le_pct,100);self.assertTrue(f.sample_ok)
    def test_timestamp_mismatch(self):
        e,q=frames();q.loc[0,'entry_open_ms']+=STEP
        with self.assertRaises(ValueError):build_matrix(e,q,0,90*STEP,profile(),(5,))
    def test_default_profile_count(self):self.assertEqual(len(list(profiles())),270)
    def test_label(self):self.assertEqual([tf_label(x) for x in (3,30,60,240,1440)],['3m','30m','1h','4h','1d'])
    def test_runner_and_filtered_post(self):
        e,q=frames();
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'run';p.mkdir();e.to_csv(p/'signals.csv',index=False);q.to_csv(p/'excursions.csv',index=False);s=dict(version=VERSION,mode=MODE,dataset_sha256='abc',start_ms=0,end_ms=90*STEP,rules={},symbols=['A','B','C'],tfs=[3],event_count=len(e),outcome_count=len(q));(p/'summary.json').write_text(json.dumps(s));out=p.parent/'matrix';m=run([p],out,profile(),(5,),min_dev=1,min_check=1);self.assertEqual(m['matrix_rows'],1);self.assertTrue((out/'reference_p01.csv').exists());self.assertEqual(len(filtered_post(p,['0','2'],4)),2)
            with self.assertRaises(ValueError):read_inputs([p,p],(5,),1)
            with self.assertRaises(FileExistsError):run([p],out,profile(),(5,))
    def test_missing_outcome(self):
        e,q=frames()
        with self.assertRaises(ValueError):build_matrix(e,q.iloc[:-1],0,90*STEP,profile(),(5,))
if __name__=='__main__':unittest.main()

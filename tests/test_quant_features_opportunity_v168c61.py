import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_opportunity_v168c61 as c
from engine.live.data import quant_features_portfolio_v168c5 as c5
from engine.live.data.quant_features_tp_sl_v163 import prepare,levels_for,ID,execute
from engine.live.data.quant_features_execution_v164 import at_horizon,Executions,ORDERS
from dashboard.views.quant_features_opportunity_v168c61_view import make_chart

ORIGIN=1760000400000//(120*c.M)*(120*c.M)

def grid(n,period=27):
    t=np.arange(n);price=100+np.sin(t*2*np.pi/period)*1.5
    a=np.column_stack([price,price+.15,price-.15,price,np.ones(n),np.ones(n)*100,np.ones(n)*50]);return a

def fixture_levels(n=150):
    a=grid(n,period=12)[:,:6];e=ORIGIN+(np.arange(n)+1)*30*c.M;return a,e

class C61Tests(unittest.TestCase):
    def test_closed_and_gap_aggregation(self):
        a=grid(16);a[4]=np.nan;b,e=c.bars(a,ORIGIN,5)
        self.assertEqual(len(b),3);self.assertTrue(np.isnan(b[0]).all());self.assertEqual(e[0],ORIGIN+5*c.M)
        b,e=c.bars(a[:1],ORIGIN+c.M,120);self.assertEqual(len(b),0)
    def test_independent_prefix_invariance(self):
        a,e=fixture_levels();full=c.independent_levels(a,e,30);self.assertTrue(full)
        for i in [40,70,90,120]:
            prefix=c.independent_levels(a[:i],e[:i],30);self.assertEqual([v['level_id'] for v in full if v['known_ms']<=e[i-1]],[v['level_id'] for v in prefix]);self.assertTrue(all(v['known_ms']>=v['pivot2_ms']+4*30*c.M for v in prefix))
    def test_gap_resets_levels(self):
        a,e=fixture_levels();a[70]=np.nan;lv=c.independent_levels(a,e,30)
        self.assertFalse(any(v['pivot1_ms']<e[70]<v['known_ms'] for v in lv))
        found,status,_=c.nearest(lv,a,e,e[73],100);self.assertEqual(status,'UNKNOWN');self.assertEqual(found,[])
    def test_native_prefix_invariance(self):
        a,e=fixture_levels();full=c.native_levels('TEST',a,e);self.assertTrue(full)
        for i in [45,70,100,125]:
            prefix=c.native_levels('TEST',a[:i],e[:i]);f,_,_=c.nearest(full,a,e,e[i-1],100);p,_,_=c.nearest(prefix,a[:i],e[:i],e[i-1],100)
            self.assertEqual([(v['level_id'],v['low'],v['high']) for v in f],[(v['level_id'],v['low'],v['high']) for v in p])
    def test_response_and_censor(self):
        a=np.tile([102,102.1,101.9,102,1,1,50],(60,1)).astype(float);lv=dict(role='SUPPORT',low=99.,high=100.)
        a[0,:4]=[101,101,99.9,100.1];a[1,:4]=[100,100.7,99.8,100.5]
        self.assertEqual(c.response(a,ORIGIN,ORIGIN,ORIGIN+60*c.M,lv,1)['response'],'DEFENSE')
        a[1,2]=98.;self.assertEqual(c.response(a,ORIGIN,ORIGIN,ORIGIN+60*c.M,lv,1)['response'],'AMBIGUOUS')
        self.assertEqual(c.response(a,ORIGIN,ORIGIN,ORIGIN+59*c.M,lv,1)['response'],'UNKNOWN')
        a[0,:4]=[98,98.3,97.9,98.1];self.assertEqual(c.response(a,ORIGIN,ORIGIN,ORIGIN+60*c.M,lv,1)['response'],'GAP_THROUGH')
    def test_replay_exact_and_refuse_mismatch(self):
        a=grid(300);f=pd.DataFrame([dict(symbol='TEST',pair_id=str(i),periodo='dev' if i<3 else 'check',direction='LONG',close_ms=ORIGIN+(i*30+1)*c.M,entry_ms=ORIGIN+(i*30+2)*c.M,p_test=1) for i in range(6)])
        p=prepare(f[ID],10,levels_for(1.),lambda s:(a,ORIGIN,np.ones(len(a),bool)),{'dev':ORIGIN+150*c.M,'check':ORIGIN+300*c.M},close_at=[10]);ref={}
        for period in ['dev','check']:
            q=c5.evaluate(p,[10],[1],p.cases.periodo.eq(period).to_numpy(),ORDERS[2],4,1,{(10,5.,2.,1)}).iloc[0];ref.update({k+'_'+period:v for k,v in q.items()})
        d,r=c.replay(p,f,'p_test',10,5,2,1,dict(order=ORDERS[2],fee=4,slip=1),ref);self.assertEqual(len(d),6);self.assertEqual(len(r),2)
        ref['return_pct_check']+=1
        with self.assertRaises(ValueError):c.replay(p,f,'p_test',10,5,2,1,dict(order=ORDERS[2],fee=4,slip=1),ref)
    def test_chart_no_post_and_frozen_level(self):
        a=grid(500);row=pd.Series(dict(close_ms=ORIGIN+200*c.M,entry_ms=ORIGIN+200*c.M,tf=3,direction='LONG',decision='Ejecutada',entry_price=100.,exit_price=101.,exit_bar_open_ms=ORIGIN+220*c.M,capital_libre_ms=ORIGIN+221*c.M,tp_pct=5.,sl_pct=2.))
        lv=pd.DataFrame([dict(method='INDEPENDENT',level_tf=15,role='SUPPORT',known_ms=ORIGIN+190*c.M,level_id='L',low=98.,high=99.,center=98.5,touch_ms=ORIGIN+210*c.M)])
        f=make_chart(a,ORIGIN,row,lv,1,60,60,False);self.assertFalse(any(x.name=='Ejecutada' for x in f.data));self.assertTrue(all(pd.Timestamp(x)<=pd.to_datetime(row.close_ms,unit='ms',utc=True) for tr in f.data for x in tr.x));self.assertTrue(any(x.name=='Ejecutada' for x in make_chart(a,ORIGIN,row,lv,1,60,60,True).data))
        lv.loc[0,'known_ms']=row.close_ms+c.M
        with self.assertRaises(ValueError):make_chart(a,ORIGIN,row,lv,1,60,60,False)
    def test_full_synthetic_six_populations(self):
        # Real C5 reference computations, real NPZ/shard/hash readers, actual native HLL and independent detector.
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/'source';root.mkdir();ds=base/'dataset';ds.mkdir();parent=base/'parent';parent.mkdir();n=12000;a=grid(n,period=300);sym='TEST';np.savez(ds/(sym+'.npz'),values=a,origin_ms=ORIGIN);digest=c.sha(ds/(sym+'.npz'));c.write_json(ds/(sym+'.json'),dict(symbol=sym,sha256=digest));c.write_json(ds/'plan.json',dict(origin_ms=ORIGIN,end_ms=ORIGIN+n*c.M));pe={'dev':ORIGIN+8500*c.M,'check':ORIGIN+n*c.M};pm=dict(dataset=str(ds),source_hashes={sym:digest},calibration_end_ms=ORIGIN+6000*c.M,development_end_ms=pe['dev'],end_ms=pe['check']);c.write_json(parent/'summary.json',pm)
            rows=[]
            for tf in [3,15]:
                for period,start in [('dev',6600),('check',8700)]:
                    for i in range(4):
                        t=ORIGIN+(start+150*i)*c.M;rows.append(dict(symbol=sym,pair_id=f'{tf}-{period}-{i}',periodo=period,tf=tf,direction='LONG',close_ms=t,entry_ms=t,**{'cohort_M1>=5':True,'cohort_M1>=10':True,'cohort_M2>=99':True},**{x[2]:1 for x in c.SPECS},**{f:1. for f,_ in c5.PRE_ORDER.values()},rsi_h1=10.,anchor_ms=t-3*tf*c.M,h2_ms=t-tf*c.M))
            f=pd.DataFrame(rows);shard=root/'cases/nov30_full_recovered_v11/TEST.csv.gz';shard.parent.mkdir(parents=True);f.drop(columns='periodo').to_csv(shard,index=False);c.write_json(root/'plan.json',{});m=dict(version='UQ_CONFLUENCE_V16',phase='COMPLETE',plan_sha256=c.sha(root/'plan.json'),parents=[dict(name='nov30_full_recovered_v11',path=str(parent),summary_sha256=c.sha(parent/'summary.json'))],symbols=[sym],start_ms=ORIGIN,end_ms=pe['check'],file_hashes={str(shard.relative_to(root)):c.sha(shard)});c.write_json(root/'summary.json',m)
            code={p.name:c.sha(p) for p in [Path(c5.__file__),Path(c5.__file__).with_name('quant_features_tp_sl_v163.py'),Path(c5.__file__).with_name('quant_features_execution_v164.py')]};hz=[45,60,120];cfg=dict(order=ORDERS[2],fee=4.,slip=1.,step=.25)
            for suffix in {x[1] for x in c.SPECS}:
                study=base/('nov30_portfolio_v168c5_'+suffix);study.mkdir();c.write_json(study/'plan.json',{});final=[]
                for name,ss,pat,tf,profile,h,tp,sl,k in c.SPECS:
                    if suffix!=ss:continue
                    paths=prepare(f[f.tf.eq(tf)][ID],120,levels_for(.25),lambda _:(a,ORIGIN,np.ones(n,bool)),pe,close_at=hz);row=dict(pattern=pat,tf=tf,profile=profile,direction='LONG',run='nov30_full_recovered_v11',exit_min=h,tp_pct=tp,sl_pct=sl,slots=k)
                    for period in ('dev','check'):
                        d=c5.evaluate(paths,[h],[k],paths.cases.periodo.eq(period).to_numpy(),ORDERS[2],4,1,{(h,tp,sl,k)}).iloc[0]
                        row.update({x+'_'+period:v for x,v in d.items()})
                    final.append(row)
                pd.DataFrame(final).to_csv(study/'finalists.csv',index=False);c.write_json(study/'summary.json',dict(version=c5.VERSION,phase='COMPLETE',source_sha256=c.sha(root/'summary.json'),code_hashes=code,file_hashes={x:c.sha(study/x) for x in ['plan.json','finalists.csv']},config=cfg,horizons=hz))
            out=base/'output'
            with patch('sys.argv',['c61','--run',str(root),'--out',str(out)]):c.main()
            man=json.loads((out/'summary.json').read_text());self.assertEqual(man['opportunities'],48);self.assertGreater(man['level_records'],0);self.assertFalse((out/'RUNNING').exists());self.assertEqual(len(pd.read_csv(out/'reconciliation.csv')),12)
            for file,sha in man['file_hashes'].items():self.assertEqual(c.sha(out/file),sha)
            self.assertNotIn('neto_pct',pd.read_csv(out/'pre.csv.gz').columns)
            self.assertTrue(pd.read_csv(out/'levels.csv.gz').known_ms.le(pd.read_csv(out/'levels.csv.gz').close_ms).all())

if __name__=='__main__':unittest.main()

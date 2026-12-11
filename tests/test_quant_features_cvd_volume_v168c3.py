import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from engine.live.data import quant_features_cvd_volume_v168c3 as c

D=1795305600000


def frame(n=180):
    i=np.arange(n);q=100.+i%7*10;d=(i%5-2)*15.
    return pd.DataFrame(dict(close_ms=D+(i+1)*c.STEP,valid=True,buy_quote=(q+d)/2,sell_quote=(q-d)/2,price_open=100.,price_high=101.,price_low=99.,price_close=100.+(i%3-1)*.2))


def row_at(f,i=140,side='LONG'):
    t=int(f.close_ms.iloc[i]);return dict(symbol='TEST',pair_id='p',tf=1,direction=side,close_ms=t,entry_ms=t+c.STEP)


class Dynamics(unittest.TestCase):
    def test_volume_delta_identity_reference(self):
        x=frame();x.loc[140,['buy_quote','sell_quote']]=[360,40];f=c.features(x);r=f.iloc[140]
        self.assertAlmostEqual(r.delta_pct,80);self.assertAlmostEqual(r.buy_pct,90)
        self.assertAlmostEqual(r.volume_rel20,400/(x.buy_quote+x.sell_quote).iloc[120:140].mean())
        self.assertAlmostEqual(r.delta_rel20,r.volume_rel20*.8);self.assertTrue(r.spike_buy)
        self.assertAlmostEqual(r.corr_volume_delta_24,np.corrcoef(f.volume_quote.iloc[117:141],f.delta_quote.iloc[117:141])[0,1])
    def test_prefix_invariant_and_no_future_in_snapshot(self):
        x=frame();r=row_at(x);f=c.features(x);g=c.features(x.iloc[:141]);pd.testing.assert_frame_equal(f.iloc[:141].reset_index(drop=True),g,check_exact=False,rtol=1e-8,atol=1e-8)
        a,_=c.inspect_case(r,f,15,D+c.DAY);b,_=c.inspect_case(r,g,0,D+c.DAY)
        pd.testing.assert_series_equal(pd.Series(a),pd.Series(b))
    def test_trigger_delay_and_short_symmetry(self):
        for side,bu,se in [('LONG',450,50),('SHORT',50,450)]:
            x=frame();x.loc[141,['buy_quote','sell_quote']]=[bu,se];r=row_at(x,side=side);f=c.features(x);_,events=c.inspect_case(r,f,15,D+c.DAY)
            for e in events[1:3]:
                self.assertEqual(e['status'],'TRIGGERED');self.assertEqual(e['trigger_ms'],r['close_ms']+c.STEP);self.assertEqual(e['policy_entry_ms'],r['close_ms']+2*c.STEP)
    def test_gap_unknown_and_zero_distinct(self):
        x=frame();x.loc[141,'valid']=False;x.loc[142,['buy_quote','sell_quote']]=[450,50];r=row_at(x);f=c.features(x);_,ev=c.inspect_case(r,f,15,D+c.DAY)
        self.assertTrue(all(e['status']=='UNKNOWN_FLOW' for e in ev[1:]));self.assertTrue(pd.isna(f.delta_quote.iloc[141]));self.assertTrue(pd.isna(f.corr_volume_delta_24.iloc[142]));self.assertTrue(pd.isna(f.volume_rel20.iloc[142]))
        x=frame();x.loc[140,['buy_quote','sell_quote']]=0;f=c.features(x);self.assertTrue(f.valid.iloc[140]);self.assertEqual(f.delta_quote.iloc[140],0);self.assertTrue(pd.isna(f.delta_pct.iloc[140]))
    def test_period_boundary(self):
        x=frame();r=row_at(x);f=c.features(x);_,ev=c.inspect_case(r,f,15,r['close_ms']+c.STEP)
        self.assertTrue(all(e['status']=='CENSORED_PERIOD' for e in ev[1:]))
    def test_constant_correlation_undefined(self):
        x=frame();x['buy_quote']=90.;x['sell_quote']=10.;f=c.features(x);self.assertTrue(pd.isna(f.corr_volume_delta_24.iloc[-1]));self.assertTrue(pd.isna(f.corr_volume_abs_delta_24.iloc[-1]))
    def test_inspector_pre_plot_contract(self):
        import sys
        from unittest.mock import MagicMock
        from dashboard.views import quant_features_cvd_volume_v168c3_view as view
        x=frame();r=row_at(x);f=c.features(x.iloc[:141]);st=MagicMock()
        st.checkbox.side_effect=[True,False];st.columns.side_effect=lambda n:[MagicMock() for _ in range(n)];st.cache_data.side_effect=lambda **_:lambda fn:fn
        with patch.dict(sys.modules,{'streamlit':st}),patch.object(view,'fingerprint',return_value=()),patch.object(view,'load_case',return_value=(f,D+c.DAY)):
            view.render('run','parent',r,'test')
        fig=st.plotly_chart.call_args.args[0];self.assertEqual(len(fig.data),5)
        self.assertTrue(all(pd.Timestamp(max(trace.x)).value//10**6<=r['close_ms'] for trace in fig.data));fig.to_json()

    def test_native_end_to_end(self):
        from engine.live.data.quant_features_footprint_v13 import paths,daystr
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);ds=root/'data';ds.mkdir();ar=root/'raw';par=root/'parent';par.mkdir();run=root/'confluence';run.mkdir();out=root/'out'
            n=1440;g=np.zeros((n,7));lines=[];aid=0
            for i in range(n):
                # buy/sell records with a genuine volume+delta spike after the signal
                q1,q2=(10.,1.) if i==141 else (1.+(i%3)*.1,1.)
                for j,(q,maker) in enumerate(((q1,False),(q2,True))):
                    aid+=1;lines.append(f'{aid},100,{q},{aid},{aid},{D+i*c.STEP+j*1000},{str(maker).lower()}')
                g[i]=[100,100,100,100,q1+q2,100*(q1+q2),50]
            p,ck=paths(ar,'TEST',daystr(D));p.parent.mkdir(parents=True)
            with zipfile.ZipFile(p,'w') as z:z.writestr('trades.csv','\n'.join(lines)+'\n')
            ck.write_text(c.sha(p)+'  '+p.name)
            np.savez_compressed(ds/'TEST.npz',values=g,origin_ms=np.int64(D));h=c.sha(ds/'TEST.npz');(ds/'TEST.json').write_text(json.dumps(dict(symbol='TEST',sha256=h)));(ds/'plan.json').write_text(json.dumps(dict(origin_ms=D,end_ms=D+c.DAY)))
            (par/'summary.json').write_text(json.dumps(dict(phase='COMPLETE',dataset_sha256='d',tfs=[1],source_hashes={'TEST':h},calibration_end_ms=D,development_end_ms=D+c.DAY//2,end_ms=D+c.DAY)))
            rel='cases/parent/TEST.csv.gz';f=run/rel;f.parent.mkdir(parents=True);r=row_at(frame());pd.DataFrame([dict(r,cohort_ALL=True)]).to_csv(f,index=False)
            (run/'plan.json').write_text(json.dumps(dict(archives={'TEST':{daystr(D):c.sha(p)}})))
            mods=('quant_features_orderflow_v151.py','quant_features_orderflow_v14.py','quant_features_footprint_v13.py','rsi_pump_divergence_v2.py','rsi_market_history_v351.py','rsi_market_core.py')
            m=dict(version='UQ_CONFLUENCE_V16',phase='COMPLETE',plan_sha256=c.sha(run/'plan.json'),parents=[dict(name='parent',path=str(par),summary_sha256=c.sha(par/'summary.json'))],dataset=str(ds),dataset_sha256='d',root=str(ar),start_ms=D,end_ms=D+c.DAY,symbols=['TEST'],cohorts=['ALL'],file_hashes={rel:c.sha(f)},code_hashes={k:c.sha(Path(c.__file__).parent/k) for k in mods});(run/'summary.json').write_text(json.dumps(m))
            with patch.object(c.shutil,'disk_usage',return_value=shutil_usage()):c.run_batch(run,out,['TEST'])
            ev=pd.read_csv(out/'shards/TEST_entries.csv.gz');self.assertEqual(ev.loc[ev.policy.eq(c.POLICIES[2]),'status'].iloc[0],'TRIGGERED')
            t=pd.read_csv(out/'shards/TEST_trades.csv.gz');self.assertTrue(t.policy.eq(c.POLICIES[2]).any());self.assertAlmostEqual(t.neto_pct.iloc[0],-.1)
            sm=json.loads((out/'summary.json').read_text());self.assertEqual(sm['phase'],'COMPLETE');self.assertTrue(all(c.sha(out/k)==v for k,v in sm['file_hashes'].items()));self.assertFalse((out/'RUNNING').exists())
            self.assertRaises(ValueError,c.run_batch,run,out,['TEST'])


def shutil_usage():
    from collections import namedtuple
    return namedtuple('Usage','total used free')(100*1024**3,0,100*1024**3)

if __name__=='__main__':unittest.main()

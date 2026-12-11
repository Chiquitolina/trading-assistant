import unittest
import tempfile, json, hashlib
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal
from engine.live.data.quant_features_context_v168c1 import (evolution,structure,structural_features,pre_rules,select,tables,snapshot,FEATURES,STEP,TF,research,run,sha)
from engine.live.data.rsi_pump_divergence_v2 import aggregate
ORIGIN=1793404800000

def grid(n=11000):
    t=np.arange(n);c=100+2*np.sin(t/80)+.0001*t+0.3*np.sin(t/13)
    return np.column_stack([c,c+.1,c-.1,c,np.ones(n),c,np.ones(n)*50])

def events(t=(10000,10100)):
    return pd.DataFrame(dict(symbol=['ETHUSDT']*len(t),direction=['LONG']*len(t),close_ms=[ORIGIN+x*STEP for x in t]))

class C1Tests(unittest.TestCase):
    def test_evolution_prefix_invariance(self):
        a=grid(); b=a.copy();b[10100:,:4]*=1.4;b[10100:,5]*=1.4
        f=events();u=['BTCUSDT','ETHUSDT'];x=evolution(f,u,ORIGIN,lambda s:a,.8);y=evolution(f,u,ORIGIN,lambda s:b,.8)
        assert_frame_equal(x,y);self.assertTrue(x.evo_btc_return_15m_lag0m.notna().all()); self.assertEqual(x.evo_coverage_15m_lag0m.tolist(),[100,100]);self.assertAlmostEqual(x.evo_btc_return_15m_lag0m.iloc[0],100*(a[9999,3]/a[9984,3]-1))
    def test_missing_coverage(self):
        a=grid();b=a.copy();b[9990]=np.nan
        x=evolution(events((10000,)),['BTCUSDT','ETHUSDT'],ORIGIN,lambda s:b if s=='ETHUSDT' else a,.8)
        self.assertTrue(np.isnan(x.evo_breadth_15m_lag0m.iloc[0]));self.assertEqual(x.evo_coverage_15m_lag0m.iloc[0],50)
    def test_native_prefix_invariance(self):
        a=grid();b=a.copy();b[10000:,:4]*=1.4;b[10000:,5]*=1.4
        f=events((9900,10000));x=structure(f,ORIGIN,lambda s:a);y=structure(f,ORIGIN,lambda s:b)
        assert_frame_equal(x,y);self.assertTrue(x.hllx_status.eq('OK').all());self.assertTrue(x.hllx_active_levels.gt(0).all())
        # native tables built through later signals vs true truncated input
        a,e=aggregate(a,ORIGIN,30); bars=pd.DataFrame(a[:,:6],columns=['open','high','low','close','volume','quoteVolume']);bars['timestamp']=e-TF
        cut=int(e[300]);p=bars.loc[bars.timestamp+TF<=cut]
        full=snapshot(bars,tables('ETHUSDT',bars),cut);prefix=snapshot(p,tables('ETHUSDT',p),cut)
        x=structural_features(full,100.,'LONG');y=structural_features(prefix,100.,'LONG');assert_frame_equal(pd.DataFrame([x]),pd.DataFrame([y]))
    def test_gap_warmup(self):
        a=grid();a[9000]=np.nan;x=structure(events((10000,)),ORIGIN,lambda s:a)
        self.assertEqual(x.hllx_status.iloc[0],'INSUFFICIENT_HISTORY');self.assertTrue(np.isnan(x.hllx_room_fav_pct.iloc[0]))
    def test_rule_unknown_and_actual_label(self):
        f=pd.DataFrame(dict(market_alignment_15m=['HEADWIND','TAILWIND','UNKNOWN','HEADWIND'],hllx_room_fav_pct=[1.,2.,3.,np.nan]))
        m,k=select(f,dict(pre_rules())['contrary_native_room_ge_1.0']);self.assertEqual(m.tolist(),[True,False,False,False]);self.assertEqual(k.tolist(),[True,True,False,False])
        with self.assertRaises(ValueError):select(f,[('neto_pct','>=',0)])
    def test_frozen_selection_check_invariant(self):
        n=80; f=pd.DataFrame(dict(symbol=['ETHUSDT']*n,pair_id=[str(i) for i in range(n)],periodo=['dev']*40+['check']*40,entry_ms=ORIGIN+np.arange(n)*60*STEP,capital_libre_ms=ORIGIN+(np.arange(n)*60+30)*STEP,neto_pct=np.tile([1.,-.5],n//2),resultado=['Tiempo']*n,p_exhaustion_24=[1]*n,rsi_h1=[12.]*n,delta_rsi=[5.]*n,market_alignment_15m=['HEADWIND']*n))
        # Synthetic only; positive returns correlate with favorable room.
        f=pd.concat([f,pd.DataFrame({c:np.tile([2.,.1],n//2) for c in FEATURES})],axis=1)
        d,_,_,r=research(f,1,5,2,2);self.assertTrue(r)
        g=f.copy();g.loc[g.periodo.eq('check'),'neto_pct']=-90.;g.loc[g.periodo.eq('check'),'hllx_room_fav_pct']=100.
        e,_,_,q=research(g,1,5,2,2);assert_frame_equal(d,e);self.assertEqual(r,q)

    def test_native_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); ds=root/'ds';a=root/'a';c=root/'c';pr=root/'parent';src=root/'source';out=root/'out'
            for p in (ds,a,c,pr,src):p.mkdir()
            def write(p,d):p.write_text(json.dumps(d))
            syms=['BTCUSDT','ETHUSDT']; n=11000;plan=dict(symbols=syms,origin_ms=ORIGIN,end_ms=ORIGIN+n*STEP);write(ds/'plan.json',plan)
            hashes={}
            for sym in syms:
                path=ds/(sym+'.npz');np.savez(path,values=grid(n),origin_ms=ORIGIN);hashes[sym]=sha(path);write(ds/(sym+'.json'),dict(symbol=sym,sha256=hashes[sym]))
            dh=hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest();write(pr/'summary.json',dict(dataset_sha256=dh,source_hashes=hashes));write(src/'summary.json',dict(dataset_sha256=dh))
            f=events((9900,10000,10100,10200));f['pair_id']=['p1','p2','p3','p4'];f['periodo']=['dev','dev','check','check'];f['entry_ms']=f.close_ms;f['capital_libre_ms']=f.entry_ms+30*STEP;f['neto_pct']=[1.,-.5,1.,-.5];f['resultado']='Tiempo';f['tf']=3;f['p_exhaustion_24']=1;f['rsi_h1']=12.;f['delta_rsi']=5.;f['market_alignment_15m']='HEADWIND'
            name='signals_30m.csv.gz';f.to_csv(a/name,index=False);write(a/'summary.json',dict(version='UQ_FEATURE_INTELLIGENCE_V168_A',phase='COMPLETE',evaluated=4,source=str(src),source_sha256=sha(src/'summary.json'),parent=str(pr),parent_sha256=sha(pr/'summary.json'),file_hashes={name:sha(a/name)}))
            name='signals_context.csv.gz';f.to_csv(c/name,index=False);write(c/'summary.json',dict(version='UQ_CONTEXT_STRUCTURE_V168_C',phase='COMPLETE',signals=4,source=str(a),source_sha256=sha(a/'summary.json'),dataset=str(ds),dataset_sha256=dh,universe=syms,config={'horizon':30},file_hashes={name:sha(c/name)}))
            run(SimpleNamespace(c_run=str(c),out=str(out),slots=1,min_coverage=.8,min_group=5,min_days=2,top=2));m=json.loads((out/'summary.json').read_text());self.assertEqual(m['signals'],4);self.assertEqual(m['phase'],'COMPLETE');self.assertTrue(all(sha(out/name)==h for name,h in m['file_hashes'].items()));self.assertFalse((out/'RUNNING').exists());self.assertEqual(len(pd.read_csv(out/'signals_c1.csv.gz')),4)

    def test_no_future_and_no_obstacle(self):
        z=pd.DataFrame();scores=pd.DataFrame({'state_at_cutoff':[]});row=structural_features((z,scores,z,z,1),100,'LONG')
        self.assertEqual(row['hllx_active_zones'],0);self.assertNotIn('hllx_room_fav_pct',row)
        self.assertEqual(len(FEATURES),127)

if __name__=='__main__':unittest.main()

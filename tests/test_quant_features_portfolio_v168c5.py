import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd
from engine.live.data.quant_features_portfolio_v168c5 import (portfolio,fills,evaluate,neighborhood,select_dev,run_context,ordered_indices,KEY,DAY)
from engine.live.data.quant_features_tp_sl_v163 import prepare,execute,levels_for,ID,MINUTE
from engine.live.data.quant_features_execution_v164 import Executions,entry_orders,at_horizon,ORDERS


def fixture():
    rng=np.random.default_rng(7);g=np.zeros((300,4));o=100+rng.normal(0,.8,300);c=o+rng.normal(0,.8,300)
    g[:,0]=o;g[:,3]=c;g[:,1]=np.maximum(o,c)+rng.uniform(0,2,300);g[:,2]=np.minimum(o,c)-rng.uniform(0,2,300)
    rows=[]
    for period,start in [('dev',0),('check',150)]:
        for i in range(24):
            j=start+1+i//3*4
            rows.append(dict(symbol='S'+str(i%5),pair_id=f'{period}{i}',periodo=period,direction='LONG' if i%2 else 'SHORT',close_ms=(j-1)*MINUTE,entry_ms=j*MINUTE,p_test=float(i%3==0),volume_rel20=float(i),impulse_atr=float(i),aligned_delta_pct_24=float(i)))
    f=pd.DataFrame(rows);end={'dev':150*MINUTE,'check':300*MINUTE};loader=lambda _: (g,0,np.ones(len(g),bool))
    paths=prepare(f[ID],10,levels_for(1.),loader,end,close_at=[1,3,10]);return f,end,loader,paths

class C5Tests(unittest.TestCase):
    def test_native_fill_equivalence(self):
        _,_,_,p=fixture()
        for h in [1,3,10]:
            w=at_horizon(p,h)
            for ti in range(5):
                for si in range(5):
                    r,n=fills(w,ti,si,4,1);native=execute(w,ti,si,4,1,detail=True)
                    np.testing.assert_array_equal(r,native.capital_libre_ms);np.testing.assert_allclose(n,native.neto_pct,rtol=0,atol=1e-12)
    def test_native_account_equivalence(self):
        rng=np.random.default_rng(8)
        for trial in range(15):
            e=np.sort(rng.integers(0,100,120))*MINUTE+DAY;rel=e+rng.integers(1,20,120)*MINUTE
            sym=rng.integers(0,12,120);net=rng.normal(0,2,120)
            frame=pd.DataFrame(dict(entry_ms=e,capital_libre_ms=rel,symbol=sym,neto_pct=net,resultado='Tiempo'))
            for k in range(1,11):
                a=portfolio(e,rel,sym,net,k);m,_=Executions(frame).account(np.arange(len(e)),k,True)
                native=[m['retorno_cuenta_pct'],m['drawdown_cierres_pct'],m['operaciones'],m['positivos_pct'],m['retorno_medio_operacion_pct'],1,m['sin_cupo'],m['simbolo_ocupado']]
                np.testing.assert_allclose(a,native,rtol=0,atol=1e-10)
    def test_time_only_and_grid(self):
        _,_,_,p=fixture();r,n=fills(at_horizon(p,3),-1,-1,4,1)
        np.testing.assert_array_equal(r,p.cases.entry_ms+3*MINUTE)
        self.assertEqual(len(evaluate(p,[1,3,10],[1,2],p.cases.periodo.eq('dev').to_numpy(),ORDERS[2],4,1)),3*26*2)
    def test_neighbors_and_selection(self):
        _,_,_,p=fixture();z=evaluate(p,[1,3,10],[1,2],p.cases.periodo.eq('dev').to_numpy(),ORDERS[2],4,1)
        z=neighborhood(z,[1,3,10],p.levels.tolist(),[1,2],1,1);self.assertTrue(z.neighbors.gt(0).all());self.assertTrue(z.neighbors_positive_fraction.between(0,1).all());q=select_dev(z,5,1,1);self.assertTrue(q.return_pct.gt(0).all())
    def test_pre_order(self):
        f,_,_,p=fixture();p.cases['volume_rel20']=f.volume_rel20.to_numpy();p.cases['volume_rel20']=np.arange(len(p.cases),dtype=float)
        ix=ordered_indices(p,np.ones(len(p.cases),bool),'Mayor volumen relativo');z=p.cases.iloc[ix]
        for _,g in z.groupby('entry_ms'):self.assertTrue(g.volume_rel20.is_monotonic_decreasing)
    def test_end_to_end_and_frozen(self):
        f,end,loader,p=fixture();args=SimpleNamespace(step=1.,min_cases=1,min_assets=1,min_ops=1,min_days=1,top=3,fee=4.,slip=1.,order=ORDERS[2]);parent=dict(development_end_ms=end['dev'],end_ms=end['check']);m=dict(end_ms=end['check']);ctx=dict(run='fixture',tf=1,direction='BOTH',profile='ALL')
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/'a';b=Path(tmp)/'b'
            rec=run_context(a,f,parent,m,args,[1,3,10],[1,2],['p_test'],ctx,loader)
            self.assertEqual(rec['dev_scenarios'],2*3*26*2)
            # Modify CHECK features and prices only, leave DEV unchanged.
            f2=f.copy();f2.loc[f2.periodo.eq('check'),'p_test']=1
            def loader2(s):
                g,o,v=loader(s);g=g.copy();g[150:]*=1.2;return g,o,v
            run_context(b,f2,parent,m,args,[1,3,10],[1,2],['p_test'],ctx,loader2)
            self.assertEqual((a/'frozen_dev.csv').read_bytes(),(b/'frozen_dev.csv').read_bytes())
    def test_unknown_no_replay(self):
        f,end,loader,p=fixture();f['p_test']=np.nan;args=SimpleNamespace(step=1.,min_cases=1,min_assets=1,min_ops=1,min_days=1,top=1,fee=4.,slip=1.,order=ORDERS[2]);parent=dict(development_end_ms=end['dev'],end_ms=end['check']);m=dict(end_ms=end['check']);ctx=dict(run='fixture',tf=1,direction='BOTH',profile='ALL')
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/'a';run_context(a,f,parent,m,args,[1],[1],['p_test'],ctx,loader);c=pd.read_csv(a/'coverage.csv');r=c[c.pattern.eq('p_test')].iloc[0];self.assertEqual(r.raw_dev,0);self.assertEqual(r.unknown_dev,24);self.assertFalse((a/'dev_p_test.csv.gz').exists())
if __name__=='__main__':unittest.main()

import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_execution_v164 import ORDERS, Executions, at_horizon, entry_orders, scenario_grid
from engine.live.data.quant_features_tp_sl_v163 import execute, prepare, sequential, MINUTE


class ExecutionMatrix(unittest.TestCase):
    def setUp(self):
        self.trades = pd.DataFrame({
            'entry_ms':[0,0,0,60,120,120], 'capital_libre_ms':[60,120,180,120,180,180],
            'symbol':['A','A','B','B','C','D'], 'pair_id':list('abcdef'),
            'neto_pct':[10.,-10,5,-5,2,-4], 'resultado':['TP','SL','Tiempo','SL','TP','SL ambiguo']})

    def test_relaxing_capacity_is_funded_and_reconciles(self):
        for n in [1,2,4]:
            orders = entry_orders(self.trades,ORDERS)
            sim = Executions(self.trades)
            stats,book = sim.account(orders[ORDERS[0]],n,detail=True)
            self.assertEqual(stats['senales'],stats['operaciones']+stats['sin_cupo']+stats['simbolo_ocupado'])
            self.assertAlmostEqual(stats['retorno_cuenta_pct'], book.aporte_neto.sum())
            self.assertLessEqual(stats['pico_posiciones'],n)
            self.assertLessEqual(book.loc[self.trades.entry_ms.eq(0),'capital_asignado'].sum(),100)
            if n==1:
                mask,acc = sequential(self.trades)
                self.assertEqual(list(book.decision.eq('Ejecutada').sort_index()), list(mask))
                self.assertAlmostEqual(acc,stats['retorno_cuenta_pct'])

    def test_ties_do_not_depend_on_input_order(self):
        for df in [self.trades,self.trades.sample(frac=1,random_state=77).reset_index(drop=True)]:
            ordr = entry_orders(df,ORDERS)
            result = {k:list(df.iloc[ix].pair_id) for k,ix in ordr.items()}
            if df is self.trades:
                reference = result
            else:
                self.assertEqual(reference,result)

    def test_symbol_limit_and_settlement_at_entry(self):
        order=entry_orders(self.trades,ORDERS)[ORDERS[0]]
        stats,book=Executions(self.trades).account(order,2,True,True)
        self.assertEqual(book.loc[1,'decision'],'Símbolo ocupado')
        self.assertEqual(book.loc[3,'decision'],'Símbolo ocupado')
        self.assertEqual(stats['pico_posiciones'],2)
        self.assertEqual(book.loc[4,'decision'],'Ejecutada')

    def test_no_drawdown_from_arbitrary_order_of_simultaneous_exits(self):
        d=self.trades.iloc[:2].copy()
        d['capital_libre_ms']=120
        stat,_=Executions(d).account(np.array([0,1]),2)
        self.assertAlmostEqual(stat['retorno_cuenta_pct'],0)
        self.assertAlmostEqual(stat['drawdown_cierres_pct'],0)

    def test_shortened_window_matches_independent_replay(self):
        g=np.array([[100,100.5,99.5,100.3],[100.3,100.7,99.5,99.9],[100,102,98,101.]],float)
        data=pd.DataFrame([dict(symbol='X',close_ms=0,entry_ms=0,direction='LONG',pair_id='abc',periodo='dev')])
        load=lambda s:(g,0,np.ones(len(g),bool))
        bounds={'dev':3*MINUTE}
        a=prepare(data,3,np.array([1.,2.]),load,bounds,close_at=(1,2,3))
        for h in [1,2,3]:
            b=prepare(data,h,a.levels,load,bounds)
            for k in range(2):
                pd.testing.assert_frame_equal(execute(at_horizon(a,h),k,k,4,1,detail=True),
                                              execute(b,k,k,4,1,detail=True))
        table=scenario_grid(a,[1,2,3],[1.,2.],[1.],[1,2],ORDERS,[False,True],4,1)
        self.assertEqual(len(table),72)
        self.assertEqual(set(table.senales),{1})

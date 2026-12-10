import unittest
import numpy as np
import pandas as pd
from engine.live.data.quant_features_tp_sl_v163 import MINUTE, execute, levels_for, prepare, sequential


def cases(entries, side='LONG'):
    return pd.DataFrame([dict(symbol='S',pair_id=str(i),periodo='check',direction=side,
                              close_ms=i-MINUTE,entry_ms=i) for i in entries])


def run(bars, side='LONG', horizon=None, entries=(0,), valid=None, boundary=None):
    grid = np.array(bars,float)
    n=len(grid)
    mask = np.ones(n,bool) if valid is None else np.array(valid)
    return prepare(cases(entries,side), horizon or n, np.array([1.,5.]),
                   lambda sym:(grid,0,mask), {'check':(n*MINUTE if boundary is None else boundary)})


class Backtest(unittest.TestCase):
    def test_paths_with_same_extrema_opposite_order(self):
        bars = [[100,102,100,101],[101,101,98,100]]
        self.assertEqual(execute(run(bars),0,0,0,0,detail=True).iloc[0].resultado,'TP')
        bars = [[100,100,98,99],[99,102,99,100]]
        self.assertEqual(execute(run(bars),0,0,0,0,detail=True).iloc[0].resultado,'SL')

    def test_both_touched_and_gap_stop_or_limit(self):
        p=run([[100,101,99,100]])
        d=execute(p,0,0,0,0,detail=True).iloc[0]
        self.assertEqual(d.resultado,'SL ambiguo')
        self.assertAlmostEqual(d.neto_pct,-1.)
        for start, expected, price in [(98,'SL',98),(102,'TP',101)]:
            p=run([[100,100,100,100],[start,104,97,100]])
            trade=execute(p,0,0,0,0,detail=True).iloc[0]
            self.assertEqual((trade.resultado,trade.exit_price),(expected,price))

    def test_short_and_expiry_costs(self):
        p=run([[100,100,98,99]],side='SHORT')
        self.assertEqual(execute(p,0,0,0,0,detail=True).iloc[0].resultado,'TP')
        out=execute(p,1,1,4,1,detail=True).iloc[0]
        self.assertEqual(out.resultado,'Tiempo')
        self.assertAlmostEqual(out.neto_pct,1.-0.0995)
        p=run([[100,100,100,100],[103,104,98,99]],side='SHORT')
        t=execute(p,0,0,0,0,detail=True).iloc[0]
        self.assertEqual((t.resultado,t.exit_price),('SL',103))

    def test_window_uses_entry_and_horizon(self):
        bars=[[100,120,80,110],[105,105,105,105],[107,108,97,100]]
        p=run(bars,horizon=1,entries=[MINUTE])
        t=execute(p,0,0,0,0,detail=True).iloc[0]
        self.assertEqual((t.entry_price,t.resultado,t.bruto_pct),(105,'Tiempo',0))
        self.assertEqual(t.capital_libre_ms,2*MINUTE)

    def test_missing_minute_and_split_boundary(self):
        bars=[[100,101,99,100]]*3
        p=run(bars,horizon=2,entries=[0,MINUTE],valid=[True,False,True],boundary=2*MINUTE)
        self.assertTrue(p.cases.empty)
        self.assertEqual(p.excluded.motivo.tolist(),['Ventana 1m incompleta','Horizonte fuera del período'])

    def test_one_position_and_compounding(self):
        d=pd.DataFrame(dict(symbol=['B','A','C','D'],pair_id=['x','y','z','w'],
                            entry_ms=[0,0,MINUTE,2*MINUTE],capital_libre_ms=[MINUTE,2*MINUTE,2*MINUTE,3*MINUTE],
                            neto_pct=[-80,10,-30,-10]))
        mask,result=sequential(d)
        self.assertEqual(mask.tolist(),[False,True,False,True])
        self.assertAlmostEqual(result,-1.)

    def test_grid_accounts_for_every_signal(self):
        p=run([[100,103,98,101],[100,102,99,100],[100,101,100,100]],horizon=1,entries=[0,MINUTE,2*MINUTE])
        self.assertEqual(len(levels_for(.5))**2,100)
        for i in range(2):
            for j in range(2):
                summary=execute(p,i,j,4,1)
                detail=execute(p,i,j,4,1,detail=True)
                self.assertEqual(summary['TP']+summary['SL']+summary['tiempo'],3)
                self.assertAlmostEqual(summary['media_neta_pct'],detail.neto_pct.mean())

import unittest
import tempfile
from pathlib import Path
import json
import numpy as np
from engine.live.data.rsi_market_backtest_v351 import *
from engine.live.data.rsi_market_history_v351 import make_plan,prepare,save_symbol,reconstruct


def fixture(n=150):
    x=np.ones((n,7));x[:,:4]=100;x[:,6]=50
    return x

class BacktestTests(unittest.TestCase):
    def test_signal_modes_and_gap(self):
        x=np.array([50,97,98,99,50,97,50,np.nan,99,98,50,99,50])
        self.assertEqual(signals(x,'SHORT',95,'DIRECT').tolist(),[1,5,11])
        self.assertEqual(signals(x,'SHORT',95,'EXIT').tolist(),[4,6,12])
        self.assertEqual(signals(x,'SHORT',95,'SUSTAINED').tolist(),[3])
        self.assertEqual(signals(x,'SHORT',95,'SECOND').tolist(),[5])
        self.assertEqual(signals(100-x,'LONG',5,'DIRECT').tolist(),[1,5,11])
    def test_prefix_causality(self):
        x=np.array([50,97,98,99,50,97,50,99,50])
        for mode in MODES:
            for k in range(1,len(x)):
                self.assertEqual(signals(x[:k],'SHORT',95,mode).tolist(),signals(x,'SHORT',95,mode)[signals(x,'SHORT',95,mode)<k].tolist())
    def test_barriers_tie_and_gap_open(self):
        x=fixture();x[10,6]=2;x[11,:4]=[100,102,98,101]
        g=Group({'AUSDT':x},'LONG',3,'DIRECT',(0,len(x)))
        r,why,end=g.outcomes(1,1,3);self.assertEqual((r[0],why[0],end[0]),(-1,'SL',0))
        x[11,:4]=100;x[12,:4]=[98,101,97,100]
        g=Group({'AUSDT':x},'LONG',3,'DIRECT',(0,len(x)));r,why,end=g.outcomes(1,1,3);self.assertAlmostEqual(r[0],-2);self.assertEqual(why[0],'SL')
        x[12,:4]=[102,103,98,100];g=Group({'AUSDT':x},'LONG',3,'DIRECT',(0,len(x)));r,why,end=g.outcomes(1,1,3);self.assertEqual((r[0],why[0]),(1,'TP'))
    def test_short_tp_and_timeout(self):
        x=fixture();x[10,6]=97;x[11,:4]=[100,100,97,99.7]
        g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(0,len(x)))
        r,why,_=g.outcomes(.3,.5,1);self.assertEqual((r[0],why[0]),(.3,'TP'))
        r,why,_=g.outcomes(5,.5,1);self.assertAlmostEqual(r[0],.3);self.assertEqual(why[0],'TIME')
    def test_gap_no_fill_or_open_halt(self):
        x=fixture();x[10,6]=97;x[12,:]=np.nan;x[50,6]=97
        g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(0,len(x)));m,t=portfolio([g],[params(g,1,1,3,.12)],0);self.assertEqual(m['trades'],0);self.assertIsNotNone(m['halt']);self.assertEqual(m['halt']['remaining'],1)
        x[11,:]=np.nan;g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(0,len(x)));m,t=portfolio([g],[params(g,1,1,3,.12)],0);self.assertEqual(m['no_entry'],1);self.assertEqual(m['trades'],1)
    def test_slot_tie_and_reuse(self):
        a=fixture();b=fixture();a[10,6]=b[10,6]=97;a[11,:4]=[100,102,100,101];b[11,:4]=[100,100,98,99];a[12,6]=97
        g=Group({'BUSDT':b,'AUSDT':a},'SHORT',95,'DIRECT',(0,len(a)));m,t=portfolio([g],[params(g,1,1,3,.12)],0)
        self.assertEqual(t[0]['symbol'],'AUSDT');self.assertEqual(m['skipped_slot'],1);self.assertAlmostEqual(t[0]['net_pct'],-1.12);self.assertEqual(len(t),2)
    def test_partition_and_delay(self):
        x=fixture();x[[10,20,40,69,75],6]=97
        g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(20,100),delay=1)
        self.assertEqual(g.signal.tolist(),[20,40]);self.assertEqual(g.entry.tolist(),[22,42])
    def test_reaction_denominator(self):
        x=fixture();x[[10,50],6]=97;x[12,:]=np.nan;x[51,:4]=[100,100,99,99]
        g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(0,len(x)));r=list(research(g,0));self.assertEqual(r[0]['complete'],2);self.assertEqual(r[1]['complete'],1);self.assertEqual(r[1]['hit_0.3_pct'],100)
    def test_higher_tf_causal(self):
        x=fixture(200);x[:,3]=np.arange(200)+100
        a=context_arrays({'AUSDT':x})['AUSDT'][5];x[160:,3]=1;b=context_arrays({'AUSDT':x})['AUSDT'][5];np.testing.assert_equal(a[:32],b[:32]);self.assertTrue(np.isnan(a[28]));self.assertEqual(a[29],100)
    def test_chart_pre_and_ambiguity_audit(self):
        from dashboard.views.rsi_market_backtest_v351_chart import inspector
        x=fixture();x[30,6]=97;x[31,:4]=[100,102,98,100]
        g=Group({'AUSDT':x},'SHORT',95,'DIRECT',(0,len(x)));m,t=portfolio([g],[params(g,1,1,3,.12)],0)
        self.assertEqual(m['ambiguous_trades'],1);self.assertTrue(t[0]['ambiguous_intrabar'])
        f=inspector(x,0,t[0],show_post=False);self.assertEqual(len(f.data),2);self.assertEqual(len(f.data[0].x),31)
        self.assertEqual(len(inspector(x,0,t[0],show_post=True).data),3)
        x[31:,:4]=999;self.assertEqual(list(f.data[0].close),list(inspector(x,0,t[0],show_post=False).data[0].close))
    def test_dataset_partial_gate_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);plan=make_plan('2026-01-01','2026-01-02',['AUSDT']);prepare(p,plan);x=fixture(2880);x[1500,:]=np.nan;save_symbol(p,plan,'AUSDT',x,[],[])
            with self.assertRaises(ValueError):read_dataset(p)
            self.assertEqual(read_dataset(p,True)[3][0]['bars'],1439)
            with (p/'AUSDT.npz').open('ab') as f:f.write(b'bad')
            with self.assertRaises(ValueError):read_dataset(p,True)
    def test_end_to_end_frozen_positive_and_negative(self):
        # Controlled synthetic RSI path (not claims about market performance).
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);ds=p/'ds';plan=make_plan('2026-01-01','2026-01-02',['AUSDT']);prepare(ds,plan);x=fixture(2880)
            for i in range(1450,2840,40):x[i,6]=99;x[i+1,:4]=[100,100,98,99]
            save_symbol(ds,plan,'AUSDT',x,[],[])
            out=p/'run';r=run(ds,out,profile='pilot',top=1,min_trades=2)
            self.assertEqual(r['matrix_rows'],64*12);self.assertIsNotNone(r['winner_id']);self.assertIsNotNone(r['test']);self.assertTrue((out/'test_trades.csv').exists());self.assertEqual(json.loads((out/'run.json').read_text())['phase'],'COMPLETE')
            with self.assertRaises(ValueError):run(ds,out,profile='pilot')
            # Insufficient minimum means no selection or test.
            out2=p/'reject';r=run(ds,out2,profile='pilot',top=1,min_trades=1000);self.assertIsNone(r['test']);self.assertFalse((out2/'test_trades.csv').exists())

if __name__=='__main__':unittest.main()

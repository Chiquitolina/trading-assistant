import unittest,tempfile,sqlite3,json,io,zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF,MIN,collective
from engine.live.data.market_intelligence_live_v11 import boundary,Store
from engine.live.data.market_intelligence_v12 import Context,frame_context,global_context,UNKNOWN
from engine.live.data.market_intelligence_history_v12 import collective_batched,merge_btc,hourly_context
from engine.live.data.market_intelligence_archive_v12 import parse

def row(d=-1,b=25,v=1.5,coverage=99):
    return dict(return_pct=d,breadth=b,median_relative_volume=v,median_return_pct=d,coverage_pct=coverage,btc_price=100)

class TestMI12(unittest.TestCase):
    def test_regime_and_divergence(self):
        rows={tf:row() for tf in TF};self.assertEqual(global_context(rows)['state'],'BEARISH EXPANSION')
        rows['1h']=row(1,75);g=global_context(rows);self.assertEqual(g['state'],'BEARISH RECOVERY');self.assertTrue(g['divergence'])
        rows={tf:row(1,75) for tf in TF};rows['1h']=row();self.assertEqual(global_context(rows)['state'],'BULLISH CONTRACTION')
        rows.pop('1D');self.assertEqual(global_context(rows)['state'],UNKNOWN)
    def test_no_context_from_directional_or_low_coverage(self):
        r=row(coverage=94);self.assertFalse(frame_context(r)['valid']);r=row();r.pop('breadth');r['directional_breadth']=20;self.assertFalse(frame_context(r)['valid'])
    def test_observed_revision_no_future_no_stale(self):
        t=1797370800000
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db.sqlite';s=Store(p);s.status(settle=75)
            for o,v in [(t+90000,-1),(t+180000,2)]:s.db.execute('INSERT INTO snapshots VALUES(?,?,?,?)',('5m',t,o,json.dumps(row(v))))
            s.db.commit();s.db.close();ctx=Context.live(p,t,t+600000)
            self.assertEqual(ctx.at('5m',t+80000),{});self.assertEqual(ctx.at('5m',t+100000)['return_pct'],-1);self.assertEqual(ctx.at('5m',t+190000)['return_pct'],2);self.assertEqual(ctx.at('5m',t+400000),{})
    def test_historical_missing_boundary(self):
        t=1797370800000;c=Context({'5m':{t:row()}});self.assertEqual(c.at('5m',t+1)['close_ms'],t);self.assertEqual(c.at('5m',t+5*MIN),{})
    def test_persistence_gap_resets(self):
        t=1797370800000;ts=[t+i*5*MIN for i in range(4)];frames={tf:{boundary(z,tf):row() for z in ts} for tf in TF}
        # 5m missing is not a required global frame; 1h missing is.
        start=1797364800000;h=3600000;ts=[start+i*h for i in range(4)];frames={tf:{boundary(z,tf):row() for z in ts} for tf in TF};frames['1h'].pop(ts[1]);frames['1h'][ts[3]]=row(1,75)
        f=Context(frames).timeline(start,ts[-1],'1h');self.assertEqual(f.state.tolist(),['BEARISH EXPANSION',UNKNOWN,'BEARISH EXPANSION','BEARISH RECOVERY']);self.assertEqual(f.persistence_min.iloc[2],0);self.assertIsNone(f.transition.iloc[2]);self.assertTrue('→' in f.transition.iloc[3])
    def test_batch_parity(self):
        ix=pd.Index(np.arange(8)*MIN,name='close_ms');p={str(i):pd.DataFrame({'return_pct':np.arange(8)-i,'relative_volume':1+np.arange(8)/10},index=ix) for i in range(3)}
        p['1'].loc[ix[3],'relative_volume']=np.nan;c=collective(p,list(p));b=collective_batched(p,list(p),ix,batch=2);pd.testing.assert_frame_equal(c,b[c.columns]);self.assertEqual(b.directional_valid_symbols.iloc[3],3)
    def test_daily_archive(self):
        x=io.BytesIO();t=1797292800000
        with zipfile.ZipFile(x,'w') as z:z.writestr('x.csv',f'{t},1,2,1,2,3,{t+86400000-1},6,1,1,1,0\n')
        self.assertEqual(parse(x.getvalue(),'1d').close_ms.iloc[0],t+86400000)
    def test_btc_conflict(self):
        d=pd.DataFrame(dict(close_ms=[300000],open=[1.],high=[2.],low=[1.],close=[2.],volume=[3.],quote_volume=[6.]));a=d.copy();a['close']=1.;self.assertRaises(ValueError,merge_btc,a,d)

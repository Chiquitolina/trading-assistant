import tempfile,unittest,sqlite3,json
from pathlib import Path
from engine.live.data.market_divergence_v13c import scan,Store,load_first,live_cycle,MIN
STEP=5*MIN
T=1800000000000
# exact close alignment
T=T//STEP*STEP

def fixture(reverse=False):
    p=[103,102,100,102,103,102,99,101,103];b=[40,38,25,35,40,39,40,45,48];d=[-1,-1,-1,4,4,4,4,4,4]
    if reverse:p=[200-x for x in p];b=[100-x for x in b];d=[-x for x in d]
    a={};f={}
    for i,(x,y,z) in enumerate(zip(p,b,d)):
        t=T+i*STEP;a[t]=(t+1000,dict(btc_price=x,breadth=y,coverage_pct=100,configured_symbols=3,valid_symbols=3));f[t]=(t+2000,dict(delta_quote=z,quote_volume=100,coverage_pct=100,configured_symbols=3,cohort='abc'))
    return a,f,T+8*STEP+2000

class DivergenceTests(unittest.TestCase):
    def test_both_directions(self):
        for reverse in (False,True):
            a,b,t=fixture(reverse);e,q=scan('5m',a,b,3,t);self.assertEqual(len(e),1);self.assertEqual(e[0]['evidence'],'CVD + BREADTH');self.assertEqual(e[0]['side'],'BEARISH' if reverse else 'BULLISH');self.assertEqual(e[0]['available_ms'],t);self.assertEqual(e[0]['confirmation_ms'],t-2000)
    def test_no_future_confirmation(self):
        a,b,t=fixture();self.assertFalse(scan('5m',a,b,3,t-1)[0]);self.assertFalse(scan('5m',a,b,3,T+6*STEP+2000)[0])
    def test_late_input(self):
        a,b,t=fixture();k=T+4*STEP;b[k]=(t+999,b[k][1]);self.assertFalse(scan('5m',a,b,3,t)[0]);self.assertEqual(scan('5m',a,b,3,t+999)[0][0]['available_ms'],t+999)
    def test_gap_cohort_coverage(self):
        for case in ('gap','cohort','coverage','pilot','count'):
            a,b,t=fixture();k=T+4*STEP
            if case=='gap':del b[k]
            elif case=='cohort':b[k][1]['cohort']='new'
            elif case=='coverage':a[k][1]['coverage_pct']=90
            elif case=='pilot':b[k][1]['pilot']=True
            else:a[k][1]['valid_symbols']=2
            self.assertFalse(scan('5m',a,b,3,t)[0],case)
    def test_single_evidence(self):
        a,b,t=fixture();a[T+6*STEP][1]['breadth']=25;self.assertEqual(scan('5m',a,b,3,t)[0][0]['evidence'],'CVD')
        a,b,t=fixture()
        for _,r in b.values():r['delta_quote']=-2
        self.assertEqual(scan('5m',a,b,3,t)[0][0]['evidence'],'BREADTH')
    def test_no_price_divergence(self):
        a,b,t=fixture();a[T+6*STEP][1]['btc_price']=100;self.assertFalse(scan('5m',a,b,3,t)[0])
    def test_first_revision_and_idempotence(self):
        a,b,t=fixture();db=sqlite3.connect(':memory:');db.execute('CREATE TABLE snapshots(tf,close_ms,observed_ms,payload)');k=T+2*STEP
        for o,v in (a[k],(t+1,dict(a[k][1],btc_price=1))):db.execute('INSERT INTO snapshots VALUES(?,?,?,?)',('5m',k,o,json.dumps(v)))
        self.assertEqual(load_first(db,'snapshots','5m',T,t+1)[k],a[k]);db.close()
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'e.db','LIVE');e=scan('5m',a,b,3,t)[0];self.assertEqual(s.write(e,t),1);self.assertEqual(s.write(e,t+1),0);r=json.loads(s.db.execute('SELECT payload FROM events').fetchone()[0]);self.assertEqual(r['recorded_ms'],t);s.db.close()
    def test_live_cycle_sqlite(self):
        a,b,t=fixture()
        with tempfile.TemporaryDirectory() as d:
            paths=[Path(d)/x for x in ('mi','flow')]
            for path,table,rows in zip(paths,('snapshots','flow'),(a,b)):
                with sqlite3.connect(path) as db:
                    db.execute('CREATE TABLE status(id,payload)');db.execute('INSERT INTO status VALUES(1,?)',(json.dumps(dict(universe=3,heartbeat_ms=t,pilot=False)),));db.execute(f'CREATE TABLE {table}(tf,close_ms,observed_ms,payload)');db.executemany(f'INSERT INTO {table} VALUES(?,?,?,?)',[('5m',k,o,json.dumps(v)) for k,(o,v) in rows.items()])
            s=Store(Path(d)/'dest','LIVE');q=live_cycle(s,*paths,3,256,t);self.assertEqual(q['new'],1);self.assertEqual(live_cycle(s,*paths,3,256,t)['new'],0);self.assertEqual(live_cycle(s,*paths,3,256,t+181000)['state'],'SOURCE_NOT_READY');s.db.close()
    def test_history_roundtrip(self):
        import pandas as pd
        from engine.live.data.market_divergence_v13c import history,TF
        a,b,t=fixture()
        with tempfile.TemporaryDirectory() as d:
            roots=[Path(d)/x for x in ('mi','flow')];uni=['BTCUSDT','AUSDT','BUSDT']
            for root,rows,meta in zip(roots,(a,b),(dict(schema='market_intelligence_v12',universe=uni,btc_start_ms=T,btc_end_ms=t),dict(schema='market_flow_history_v13',universe=uni,pilot=False,start_ms=T,end_ms=t))):
                root.mkdir();(root/'manifest.json').write_text(json.dumps(meta))
                for tf in TF:
                    df=pd.DataFrame([dict(close_ms=k,**r) for k,(_,r) in rows.items()]) if tf=='5m' else pd.DataFrame(columns=['close_ms']);df.to_csv(root/f'{tf}.csv.gz',index=False)
            s=Store(Path(d)/'hist.db','HISTORICAL');history(s,*roots,3);e=json.loads(s.db.execute('SELECT payload FROM events').fetchone()[0]);self.assertEqual(e['origin'],'RECONSTRUCTED');self.assertEqual(e['available_ms'],e['confirmation_ms']);s.db.close()

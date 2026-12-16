"""Causal collective divergence candidates. No network, trading or source writes.
Pivots are BTC CLOSE extrema, not intrabar highs/lows. First observed revisions only.
"""
import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from engine.live.data.market_intelligence_v1 import TF, MIN
from engine.live.data.market_intelligence_live_v11 import boundary
from engine.live.data.market_intelligence_v12 import num

LEFT=2; RIGHT=2; MAX_DISTANCE=48; MIN_DISTANCE=3
PRICE_MIN=.10; BREADTH_MIN=5.; FLOW_MIN=1.; COVERAGE=95.
RULE='v13c_close_pivot_2x2_d48_p010_b5_f1'

def connect_ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=5)

def valid_pair(a,b,expected):
    if not a or not b or a.get('pilot') or b.get('pilot'):return False
    p,br,d,q,ca,cb=[num(x) for x in (a.get('btc_price'),a.get('breadth'),b.get('delta_quote'),b.get('quote_volume'),a.get('coverage_pct'),b.get('coverage_pct'))]
    return (all(x is not None for x in (p,br,d,q,ca,cb)) and p>0 and 0<=br<=100 and q>0 and abs(d)<=q+1e-6 and min(ca,cb)>=COVERAGE and a.get('configured_symbols')==b.get('configured_symbols')==expected and isinstance(b.get('cohort'),str) and bool(b['cohort']) and num(a.get('valid_symbols')) is not None and 0<float(a['valid_symbols'])<=expected)

def scan(tf,mi,flow,expected,asof,mode='LIVE'):
    """Maps timestamp -> (first observed timestamp, payload); immutable inputs.
    Every event carries the actual availability of ALL inputs used, including right bars.
    Historical availability is idealized candle close, not a live observation.
    """
    step=TF[tf]*MIN; events=[]; segment=[]; previous={};last=None;valid=0;pivots=0
    for t in sorted(set(mi)|set(flow)):
        if t>asof:break
        oa,a=mi.get(t,(0,{}));ob,b=flow.get(t,(0,{}))
        ok=(boundary(t,tf)==t and t<=oa<=asof and t<=ob<=asof and valid_pair(a,b,expected))
        if not ok:
            segment=[];previous={};last=None;continue
        # No gap bridging. Flow cohort identity exact; breadth identity unavailable,
        # so require stable valid count (not proof of same members).
        cohort=(b['cohort'],a['valid_symbols'])
        if last is None or t-last!=step or segment[-1]['cohort']!=cohort:
            segment=[];previous={}
        r=dict(t=t,available=max(oa,ob),price=float(a['btc_price']),breadth=float(a['breadth']),delta=float(b['delta_quote']),quote=float(b['quote_volume']),pressure=float(b['delta_quote'])/float(b['quote_volume'])*100,coverage=min(float(a['coverage_pct']),float(b['coverage_pct'])),cohort=cohort)
        segment.append(r);last=t;valid+=1
        # Bound memory for long historical segments; indices relative to list.
        if len(segment)>MAX_DISTANCE+LEFT+RIGHT+1:segment.pop(0)
        if len(segment)<LEFT+RIGHT+1:continue
        i=len(segment)-1-RIGHT;cur=segment[i];w=segment[i-LEFT:i+RIGHT+1];p=cur['price'];others=[x['price'] for x in w if x['t']!=cur['t']]
        kind='LOW' if p<min(others) else 'HIGH' if p>max(others) else None
        if not kind:continue
        pivots+=1;old=previous.get(kind);previous[kind]=cur['t']
        if old is None or not MIN_DISTANCE<= (cur['t']-old)//step <=MAX_DISTANCE:continue
        j=next((j for j,x in enumerate(segment) if x['t']==old),None)
        if j is None or j<LEFT:continue
        prev=segment[j];span=segment[j+1:i+1];used=segment[j-LEFT:i+RIGHT+1]
        price_pct=100*(p/prev['price']-1);breadth_pp=cur['breadth']-prev['breadth'];delta=sum(x['delta'] for x in span);quote=sum(x['quote'] for x in span);pressure=100*delta/quote
        sign=1 if kind=='LOW' else -1
        if sign*price_pct>-PRICE_MIN:continue
        br=sign*breadth_pp>=BREADTH_MIN;fl=sign*pressure>=FLOW_MIN
        if not (br or fl):continue
        # Comparison at the SAME BTC pivot times, not independent indicator pivots.
        available=max(x['available'] for x in used);total=0.;points=[]
        for x in used:
            total+=x['delta'];points.append(dict(close_ms=x['t'],btc_price=x['price'],breadth=x['breadth'],cvd=total,pressure=x['pressure']))
        events.append(dict(event_id=f'{RULE}:{tf}:{kind}:{old}:{cur["t"]}',rule=RULE,tf=tf,side='BULLISH' if sign==1 else 'BEARISH',evidence='CVD + BREADTH' if br and fl else 'BREADTH' if br else 'CVD',pivot1_ms=old,pivot2_ms=cur['t'],confirmation_ms=t,available_ms=available,price_change_pct=price_pct,breadth_change_pp=breadth_pp,cvd_change_usdt=delta,span_pressure_pct=pressure,coverage_min_pct=min(x['coverage'] for x in used),flow_cohort=cohort[0],breadth_valid_count=cohort[1],breadth_cohort_verified=False,mode=mode,points=points))
    return events,dict(valid_pairs=valid,pivots=pivots,latest_pair_ms=last,events_in_scan=len(events))

def load_first(db,table,tf,start,end):
    if table not in ('snapshots','flow'):raise ValueError('invalid table')
    out={}
    for c,o,p in db.execute(f'SELECT close_ms,observed_ms,payload FROM {table} WHERE tf=? AND close_ms BETWEEN ? AND ? AND observed_ms<=? ORDER BY close_ms,observed_ms',(tf,start,end,end)):
        if c not in out:out[c]=(o,json.loads(p))
    return out

def status(db):
    r=db.execute('SELECT payload FROM status WHERE id=1').fetchone();return json.loads(r[0]) if r else {}

class Store:
    def __init__(self,path,mode):
        Path(path).parent.mkdir(parents=True,exist_ok=True);self.db=sqlite3.connect(path,timeout=10);self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY,tf TEXT,available_ms INTEGER,recorded_ms INTEGER,payload TEXT)');self.db.execute('CREATE INDEX IF NOT EXISTS event_tf ON events(tf,available_ms)');self.db.execute('CREATE TABLE IF NOT EXISTS status(id INTEGER PRIMARY KEY,payload TEXT)');self.db.execute('CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY,mode TEXT,rule TEXT,started_ms INTEGER)');self.db.execute('INSERT OR IGNORE INTO metadata VALUES(1,?,?,?)',(mode,RULE,int(time.time()*1000)));m=self.db.execute('SELECT mode,rule,started_ms FROM metadata').fetchone();self.db.commit()
        if m[:2]!=(mode,RULE):raise ValueError('use separate database for mode/rule')
        self.started=m[2]
    def write(self,events,now):
        n=0
        for e in events:
            e=dict(e,recorded_ms=now,origin='RECONSTRUCTED' if e['mode']=='HISTORICAL' else 'OBSERVED_REPLAY' if e['available_ms']<self.started else 'LIVE_DETECTED')
            c=self.db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)',(e['event_id'],e['tf'],e['available_ms'],now,json.dumps(e,allow_nan=False)));n+=c.rowcount
        self.db.commit();return n
    def heartbeat(self,**r):
        self.db.execute('INSERT OR REPLACE INTO status VALUES(1,?)',(json.dumps(r,allow_nan=False),));self.db.commit()

def live_cycle(store,mi_path,flow_path,expected,bars,now):
    audit={};new=0
    with closing(connect_ro(mi_path)) as a,closing(connect_ro(flow_path)) as b:
        sa,sb=status(a),status(b)
        if any(not s or s.get('pilot') or not 0<=now-s.get('heartbeat_ms',0)<=180000 or s.get('universe')!=expected for s in (sa,sb)):
            # V1.1 status uses universe field; fail closed on unknown or stale.
            return dict(state='SOURCE_NOT_READY',frames={},new=0)
        for tf,m in TF.items():
            start=boundary(now,tf)-bars*m*MIN;mi=load_first(a,'snapshots',tf,start,now);fl=load_first(b,'flow',tf,start,now);events,q=scan(tf,mi,fl,expected,now);q.update(mi_rows=len(mi),flow_rows=len(fl));audit[tf]=q;new+=store.write(events,max(now,int(time.time()*1000)))
    return dict(state='OK',frames=audit,new=new)

def history(store,mi_path,flow_path,expected):
    import pandas as pd
    roots=[Path(mi_path),Path(flow_path)];a,b=[json.loads((p/'manifest.json').read_text()) for p in roots]
    if a.get('schema')!='market_intelligence_v12' or b.get('schema')!='market_flow_history_v13' or b.get('pilot') or set(a['universe'])!=set(b['universe']) or len(a['universe'])!=expected:raise ValueError('require matching full V1.2/V1.3 historical universes')
    start=max(a['btc_start_ms'],b['start_ms']);end=min(a['btc_end_ms'],b['end_ms']);now=int(time.time()*1000);audit={};total=0
    if start>=end:raise ValueError('no common historical interval')
    for tf in TF:
        maps=[]
        for root in roots:
            d=pd.read_csv(root/f'{tf}.csv.gz').set_index('close_ms');d=d.loc[(d.index>=start)&(d.index<=end)]
            if d.index.has_duplicates:raise ValueError('duplicate close')
            maps.append({int(t):(int(t),r) for t,r in d.to_dict('index').items()})
        e,q=scan(tf,*maps,expected,end,'HISTORICAL');total+=store.write(e,now);audit[tf]=q;print('DIVERGENCE_HISTORY',tf,q,flush=True)
    store.heartbeat(mode='HISTORICAL',state='COMPLETE',frames=audit,heartbeat_ms=now,universe=expected,new=total)

def main():
    p=argparse.ArgumentParser();p.add_argument('--mi-db');p.add_argument('--flow-db');p.add_argument('--mi-history');p.add_argument('--flow-history');p.add_argument('--db',required=True);p.add_argument('--universe',required=True);p.add_argument('--bars',type=int,default=256);p.add_argument('--poll',type=int,default=30);p.add_argument('--once',action='store_true');a=p.parse_args();uni=set(Path(a.universe).read_text(encoding='utf-8-sig').split())|{'BTCUSDT'};expected=len(uni)
    hist=bool(a.mi_history or a.flow_history)
    if hist and not(a.mi_history and a.flow_history) or not hist and not(a.mi_db and a.flow_db):p.error('provide both source paths for one mode')
    if a.bars<64 or a.bars>4096 or a.poll<10:p.error('invalid bars/poll')
    if any(Path(a.db).resolve()==Path(x).resolve() for x in (a.mi_db,a.flow_db) if x):p.error('independent destination required')
    store=Store(a.db,'HISTORICAL' if hist else 'LIVE')
    if hist:history(store,a.mi_history,a.flow_history,expected);return
    last_log=0;last_state=None
    while True:
        now=int(time.time()*1000)
        try:r=live_cycle(store,a.mi_db,a.flow_db,expected,a.bars,now)
        except (OSError,sqlite3.Error,ValueError,KeyError,TypeError) as e:r=dict(state='ERROR',error=str(e),frames={},new=0)
        store.heartbeat(mode='LIVE',universe=expected,heartbeat_ms=int(time.time()*1000),**r)
        if a.once or r['new'] or r['state']!=last_state or now-last_log>=300000:
            print('DIVERGENCE_V13C',r,flush=True);last_log=now;last_state=r['state']
        if a.once:break
        time.sleep(a.poll)

if __name__=='__main__':main()

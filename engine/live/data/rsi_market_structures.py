"""V3.4 independent causal RSI structures. No divergence gate or exchange calls."""
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from contextlib import contextmanager, closing
from engine.live.data.rsi_market_core import TF_MS, PERIODS, wilder
from engine.live.data.rsi_market_registry import pack, unpack
from engine.live.data.rsi_market_post_rsi import wilder_states

ROOT=Path(__file__).resolve().parents[3]
VERSION='3.4'
RADIUS=2
LOOKBACK=60
MIN_SEP=5
TOL=2.5
BREAK_BUFFER=1.0
MAX_POST=120
FAMILIES=('HORIZONTAL','TRENDLINE','COMPRESSION','RECONSTRUCTION')
TERMINAL=('COMPLETED','GAP','OUT_OF_DOMAIN','GEOMETRY_EXPIRED')

def structure_path():
    return Path(os.getenv('RSI_STRUCTURE_PATH',str(ROOT/'reports/rsi_market_v34/structures.sqlite3')))

def status_key(tf): return f'rsi-market:v34:structures:{tf}:status'

def pivots(values, times):
    out=[]
    for i in range(RADIUS,len(values)-RADIUS):
        v=values[i]; neighbors=values[i-RADIUS:i]+values[i+1:i+RADIUS+1]
        if v is None or any(x is None for x in neighbors): continue
        for side in ('UPPER','LOWER'):
            if all(v>x if side=='UPPER' else v<x for x in neighbors):
                out.append(dict(i=i,side=side,close_ms=times[i],confirmed_ms=times[i+RADIUS],value=v))
    return out

def line(points,step,horizontal=False):
    a,b=points[0],points[-1]
    slope=0. if horizontal else (b['value']-a['value'])/((b['close_ms']-a['close_ms'])/step)
    value=sum(p['value'] for p in points)/len(points) if horizontal else a['value']
    residual=max(abs(p['value']-(value+slope*(p['close_ms']-a['close_ms'])/step)) for p in points)
    # Frozen band includes all anchors, minimum half-width 0.5.
    return dict(side=a['side'],origin_ms=a['close_ms'],value=value,slope=slope,half_width=max(.5,residual))

def at(bound,t,step): return bound['value']+bound['slope']*(t-bound['origin_ms'])/step

def band(bound,t,step):
    v=at(bound,t,step); return v-bound['half_width'],v+bound['half_width']

def contacts_ok(points,series):
    for a,b in zip(points,points[1:]):
        if b['i']-a['i']<MIN_SEP: return False
        between=series[a['i']+1:b['i']]
        if not between or any(v is None for v in between): return False
        depth=min(a['value'],b['value'])-min(between) if a['side']=='UPPER' else max(between)-max(a['value'],b['value'])
        if depth<5: return False
    return True

def respects(bound,series,times,step,start,end):
    for i in range(start,end+1):
        v=series[i]
        if v is None: return False
        lo,hi=band(bound,times[i],step)
        if (bound['side']=='UPPER' and v>hi+BREAK_BUFFER) or (bound['side']=='LOWER' and v<lo-BREAK_BUFFER): return False
    return True

def price_context(bars,times):
    # Independent price pivots, not RSI anchors and not an HLL reconstruction.
    hi=[b['high'] for b in bars]; lo=[b['low'] for b in bars]
    result={}
    for side,seq in [('UPPER',hi),('LOWER',lo)]:
        pts=[p for p in pivots(seq,times) if p['side']==side][-2:]
        if len(pts)!=2: result[side]=dict(label='UNKNOWN',anchors=pts); continue
        a,b=pts
        change=100*(b['value']/a['value']-1)
        label=('HH' if change>.01 else 'LH' if change<-.01 else 'EH') if side=='UPPER' else ('HL' if change>.01 else 'LL' if change<-.01 else 'EL')
        result[side]=dict(label=label,anchors=pts,change_pct=change)
    return result

def detect(symbol,tf,period,bars,series):
    """Only structures newly confirmable at the last closed bar. No synthetic prior observations."""
    step=TF_MS[tf]; n=len(bars)
    if len(series)!=n or n<LOOKBACK: return []
    times=[b['timestamp']+step for b in bars]
    if any(b-a!=step for a,b in zip(times,times[1:])): raise ValueError('non-contiguous input')
    start=n-LOOKBACK; recent=[p for p in pivots(series[start:],times[start:])]
    for p in recent: p['i']+=start
    if not any(p['confirmed_ms']==times[-1] for p in recent): return []
    groups={s:[p for p in recent if p['side']==s] for s in ('UPPER','LOWER')}
    target=times[-1]; result=[]; context=None
    def emit(family,kind,points,bounds):
        nonlocal context
        if max(p['confirmed_ms'] for p in points)!=target: return
        if any(not respects(b,series,times,step,min(p['i'] for p in points if p['side']==b['side']),n-1) for b in bounds): return
        if any(not 0<=at(b,target,step)<=100 for b in bounds): return
        if context is None: context=price_context(bars[start:],times[start:])
        anchors=[{k:v for k,v in p.items() if k!='i'} for p in sorted(points,key=lambda p:p['close_ms'])]
        identity=[VERSION,symbol,tf,period,kind,[(p['side'],p['close_ms']) for p in anchors]]
        sid=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
        result.append(dict(structure_id=sid,symbol=symbol,tf=tf,period=period,family=family,kind=kind,
            confirmed_ms=target,anchors=anchors,bounds=bounds,price_context=context,
            pre=[dict(b,rsi=v) for b,v in zip(bars[start:],series[start:])],version=VERSION))
    for side,pts in groups.items():
        if len(pts)<3: continue
        a=pts[-3:]
        if not contacts_ok(a,series): continue
        vals=[p['value'] for p in a]
        if max(vals)-min(vals)<=TOL:
            emit('HORIZONTAL','RESISTANCE' if side=='UPPER' else 'SUPPORT',a,[line(a,step,True)])
        else:
            d=[y-x for x,y in zip(vals,vals[1:])]; bound=line(a,step)
            if (all(x>0 for x in d) or all(x<0 for x in d)) and abs(vals[-1]-vals[0])>=5 and abs(bound['slope'])>=.1 and bound['half_width']<=TOL:
                emit('TRENDLINE',side+('_ASC' if bound['slope']>0 else '_DESC'),a,[bound])
    # Range candidate: three independent contacts on both frozen horizontal sides.
    ru,rl=groups['UPPER'][-3:],groups['LOWER'][-3:]
    if len(ru)==len(rl)==3 and contacts_ok(ru,series) and contacts_ok(rl,series):
        if all(max(p['value'] for p in a)-min(p['value'] for p in a)<=TOL for a in (ru,rl)):
            upper,lower=line(ru,step,True),line(rl,step,True)
            if band(upper,target,step)[0]-band(lower,target,step)[1]>=5:
                emit('HORIZONTAL','RANGE',ru+rl,[upper,lower])
    u,l=groups['UPPER'][-2:],groups['LOWER'][-2:]
    if len(u)==len(l)==2 and contacts_ok(u,series) and contacts_ok(l,series):
        up,low=line(u,step),line(l,step)
        t0=max(u[0]['close_ms'],l[0]['close_ms'])
        width0=band(up,t0,step)[0]-band(low,t0,step)[1]
        width1=band(up,target,step)[0]-band(low,target,step)[1]
        if up['slope']<=-.1 and low['slope']>=.1 and width0>0 and 2<=width1<=.8*width0:
            emit('COMPRESSION','CONVERGING',u+l,[up,low])
        elif u[1]['value']-u[0]['value']>=3 and l[1]['value']-l[0]['value']>=3 and width0>0 and width1>0:
            emit('RECONSTRUCTION','RECONSTRUCTION_UP',u+l,[low])
        elif u[0]['value']-u[1]['value']>=3 and l[0]['value']-l[1]['value']>=3 and width0>0 and width1>0:
            emit('RECONSTRUCTION','RECONSTRUCTION_DOWN',u+l,[up])
    return result


def initial_state(e):
    return dict(sides={b['side']:dict(broken=False,ever_broken=False,touch=False,run=0) for b in e['bounds']},last=e['confirmed_ms'],bars=0,geometry=dict(tf=e['tf'],bounds=e['bounds']))


def advance_structure(e,state,t,value):
    """State machine at a single observed close; no order inferred within a bar."""
    step=TF_MS[e['tf']]; events=[]
    if t<=state['last']: return None,events
    if t!=state['last']+step or value is None:
        return 'GAP',[dict(kind='GAP',side='',close_ms=t,value=value)]
    state['last']=t; state['bars']+=1
    def record(kind,side): events.append(dict(kind=kind,side=side,close_ms=t,value=value))
    for b in e['bounds']:
        side=b['side']; s=state['sides'][side]; lo,hi=band(b,t,step)
        if not 0<=at(b,t,step)<=100:
            record('OUT_OF_DOMAIN',side); return 'OUT_OF_DOMAIN',events
        # For a compression, crossing boundaries invalidates the geometry.
        if len(e['bounds'])==2 and band(e['bounds'][0],t,step)[0]<=band(e['bounds'][1],t,step)[1]:
            record('GEOMETRY_EXPIRED',''); return 'GEOMETRY_EXPIRED',events
        adverse=value>hi+BREAK_BUFFER if side=='UPPER' else value<lo-BREAK_BUFFER
        inside=value<lo-BREAK_BUFFER if side=='UPPER' else value>hi+BREAK_BUFFER
        contact=lo<=value<=hi
        if not s['broken']:
            if adverse:
                s['run']+=1; s['touch']=False
                if s['run']>=2:
                    s.update(broken=True,ever_broken=True,run=0); record('BREAK_UP' if side=='UPPER' else 'BREAK_DOWN',side)
            else:
                s['run']=0
                if contact and not s['touch']: s['touch']=True; record('CONTACT',side)
                if inside and s['touch']: s['touch']=False; record('DEFENSE',side)
        else:
            if inside:
                s['run']+=1; s['touch']=False
                if s['run']>=2:
                    s.update(broken=False,run=0); record('RECLAIM',side)
            else:
                s['run']=0
                if contact and not s['touch']: s['touch']=True; record('RETEST',side)
                if adverse and s['touch']: s['touch']=False; record('RETEST_HELD',side)
    if state['bars']>=MAX_POST:
        record('COMPLETED',''); return 'COMPLETED',events
    return 'TRACKING',events

SCHEMA='''
CREATE TABLE IF NOT EXISTS structures(id TEXT PRIMARY KEY,symbol TEXT NOT NULL,tf TEXT NOT NULL,period INTEGER NOT NULL,family TEXT NOT NULL,kind TEXT NOT NULL,confirmed_ms INTEGER NOT NULL,first_seen_ms INTEGER NOT NULL,source_id TEXT,state TEXT NOT NULL,last_ms INTEGER NOT NULL,payload BLOB NOT NULL,runtime TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS structures_active ON structures(tf,symbol,period,state);
CREATE INDEX IF NOT EXISTS structures_query ON structures(tf,period,confirmed_ms DESC);
CREATE TABLE IF NOT EXISTS transitions(id TEXT NOT NULL,close_ms INTEGER NOT NULL,kind TEXT NOT NULL,side TEXT NOT NULL,value REAL,observed_ms INTEGER NOT NULL,source_id TEXT,PRIMARY KEY(id,close_ms,kind,side));
CREATE TABLE IF NOT EXISTS samples(symbol TEXT NOT NULL,tf TEXT NOT NULL,close_ms INTEGER NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(symbol,tf,close_ms));
CREATE TABLE IF NOT EXISTS checkpoints(symbol TEXT NOT NULL,tf TEXT NOT NULL,close_ms INTEGER NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(symbol,tf));
'''

class StructuralRegistry:
    def __init__(self,path=None,min_free=2*1024**3,max_bytes=512*1024**2):
        self.path=Path(path or structure_path()); self.min_free=min_free; self.max_bytes=max_bytes
        if min_free<0 or max_bytes<1024**2: raise ValueError('invalid storage limits')
    def size(self): return sum(p.stat().st_size for p in [self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-shm')] if p.exists())
    def advance(self,tf,target,by_symbol,source_id,observed_ms):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if self.size()>=self.max_bytes or shutil.disk_usage(self.path.parent).free<self.min_free: raise OSError('V34 storage guard')
        step=TF_MS[tf]; counts=dict(inserted=0,transitions=0,scanned=0,eligible={str(p):0 for p in PERIODS})
        if target%step or observed_ms<target: raise ValueError('invalid close')
        with closing(sqlite3.connect(self.path,timeout=3)) as c:
            c.execute('PRAGMA journal_mode=WAL'); c.executescript(SCHEMA)
            with c:
                for symbol,bars in by_symbol.items():
                    if not bars or bars[-1]['timestamp']+step!=target or any(b['timestamp']-a['timestamp']!=step for a,b in zip(bars,bars[1:])): continue
                    checkpoint=c.execute('SELECT close_ms,payload FROM checkpoints WHERE symbol=? AND tf=?',(symbol,tf)).fetchone()
                    if checkpoint and checkpoint[0]>=target: continue
                    counts['scanned']+=1; last_values={}; sample=False
                    previous=unpack(checkpoint[1]) if checkpoint and checkpoint[0]+step==target else None
                    # Freeze the actually observed history; a rolling Redis buffer never re-seeds a continuous period.
                    history=(previous['bars']+[bars[-1]])[-LOOKBACK:] if previous else bars[-LOOKBACK:]
                    seed_map={}; prices=[b['close'] for b in bars]
                    for period in PERIODS:
                        key=str(period); old=previous['periods'].get(key) if previous else None
                        if old:
                            delta=bars[-1]['close']-previous['bars'][-1]['close']
                            gain=(old['gain']*(period-1)+max(0,delta))/period
                            loss=(old['loss']*(period-1)+max(0,-delta))/period
                            v=50. if gain==loss==0 else 100. if loss==0 else 100-100/(1+gain/loss)
                            series=(old['series']+[v])[-LOOKBACK:]
                        elif len(bars)>=5*period+LOOKBACK and history==bars[-LOOKBACK:]:
                            gain,loss=wilder_states(prices,period)[-1]; series=wilder(prices,period)[-LOOKBACK:]; v=series[-1]
                        else:
                            series=[None]*len(history); v=None
                        eligible=v is not None
                        if eligible: seed_map[key]=dict(gain=gain,loss=loss,series=series)
                        last_values[key]=v
                        if eligible: counts['eligible'][str(period)]+=1
                        active=c.execute("SELECT id,runtime FROM structures WHERE symbol=? AND tf=? AND period=? AND state='TRACKING'",(symbol,tf,period)).fetchall()
                        for sid,raw in active:
                            state=json.loads(raw); new,events=advance_structure(state['geometry'],state,target,v)
                            if new is None: continue
                            if v is not None and new!='GAP': sample=True
                            c.execute('UPDATE structures SET state=?,last_ms=?,runtime=? WHERE id=?',(new,state['last'],json.dumps(state),sid))
                            for event in events:
                                c.execute('INSERT OR IGNORE INTO transitions VALUES (?,?,?,?,?,?,?)',(sid,event['close_ms'],event['kind'],event['side'],event['value'],observed_ms,source_id)); counts['transitions']+=1
                        if eligible:
                            for e in detect(symbol,tf,period,history,series):
                                cur=c.execute('INSERT OR IGNORE INTO structures VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(e['structure_id'],symbol,tf,period,e['family'],e['kind'],target,observed_ms,source_id,'TRACKING',target,pack(e),json.dumps(initial_state(e))))
                                counts['inserted']+=cur.rowcount
                    if sample: c.execute('INSERT OR IGNORE INTO samples VALUES (?,?,?,?)',(symbol,tf,target,pack(dict(bars[-1],rsi=last_values))))
                    c.execute('INSERT OR REPLACE INTO checkpoints VALUES (?,?,?,?)',(symbol,tf,target,pack(dict(bars=history,periods=seed_map))))
        return counts

@contextmanager
def open_structures(path=None):
    p=Path(path or structure_path()).resolve(); c=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=3)
    try:
        c.row_factory=sqlite3.Row; yield c
    finally: c.close()

def detail(c,sid):
    row=c.execute('SELECT * FROM structures WHERE id=?',(sid,)).fetchone()
    if row is None: return None
    e=unpack(row['payload']); e.update(state=row['state'],last_ms=row['last_ms'],first_seen_ms=row['first_seen_ms'],source_id=row['source_id'])
    post=[]
    for r in c.execute('SELECT close_ms,payload FROM samples WHERE symbol=? AND tf=? AND close_ms>? AND close_ms<=? ORDER BY close_ms',(e['symbol'],e['tf'],e['confirmed_ms'],e['last_ms'])):
        b=unpack(r['payload']); b['rsi']=b['rsi'].get(str(e['period'])); post.append(b)
    return e,post,[dict(r) for r in c.execute('SELECT close_ms,kind,side,value,observed_ms,source_id FROM transitions WHERE id=? ORDER BY close_ms,kind,side',(sid,))]

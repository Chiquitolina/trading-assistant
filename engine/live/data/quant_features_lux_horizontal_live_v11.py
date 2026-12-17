"""Read-only enrichment of LIVE V1. No API calls or changes to frozen V2/V3."""
import argparse
import fcntl
import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_horizontal_live_v1 as live
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v33 as v33

VERSION='UQ_LUX_HORIZONTAL_LIVE_V11'
STEP=live.STEP
MIN=60_000
HORIZONS=(15,30,60,120,240)
FRESH=60_000
WATCH=0.5  # fixed research episode threshold, independent of UI
MAX_GROUP_WIDTH=.007  # display-only cap, not a detector/rule
DEFAULT_IN=live.ROOT/'lux_horizontal_live_v1'
DEFAULT_OUT=live.ROOT/'lux_horizontal_live_v11'
ADV=('B_BREADTH_PRE50','B_RANGE_RATIO_2H_LE1','B_BASE_3_4_6','B_SIGNAL_LE3')
RULES=tuple(v33.RULES)+ADV


def clean(x):
    if isinstance(x,dict):return {k:clean(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)):return [clean(v) for v in x]
    if isinstance(x,np.generic):return clean(x.item())
    if isinstance(x,float) and not math.isfinite(x):return None
    return x


def groups(levels):
    """Group intersecting bands only if all share overlap; never chain. Display only."""
    out=[]
    for z in sorted(levels,key=lambda a:(a['low'],a['high'],a['memory_id'])):
        if out:
            g=out[-1]
            high=max(g['high'],z['high'])
            if z['low']<=g['intersection_high'] and high/g['low']-1<=MAX_GROUP_WIDTH:
                g['high']=high;g['intersection_high']=min(g['intersection_high'],z['high'])
                g['members'].append(z);continue
        out.append(dict(low=z['low'],high=z['high'],intersection_high=z['high'],members=[z]))
    for g in out:
        m=g['members']
        # Stable only while identical member composition / geometry. No fabricated transition on regroup.
        ids=sorted(z['memory_id'] for z in m)
        g['zone_id']=hashlib.sha256(json.dumps(ids).encode()).hexdigest()[:24]
        g['center']=(g['low']+g['high'])/2
        g['first_seen_ms']=max(z['first_seen_ms'] for z in m)
        g['families']=sorted({f for z in m for f in z['families']})
        g['anchors']=len({a for z in m for a in z['anchors']})
        g['members_n']=len(m)
    return out


def bars(state):
    return pd.DataFrame(state['bars'],columns=live.v1.COLS)


def safe_ratio(a,b):
    return float(a/b) if b>0 and math.isfinite(a) and math.isfinite(b) else None


def pre_context(b):
    """Current closed PRE; last closed bar volume vs preceding 20, not live signal volume."""
    out={}
    for h in (2,4,6):
        n=h*2
        out[f'range_{h}h']=float(v31.span(b.iloc[-n:])) if len(b)>=n else None
        out[f'compression_{h}h']=safe_ratio(v31.span(b.iloc[-n:]),v31.span(b.iloc[-2*n:-n])) if len(b)>=2*n else None
    windows=[h for h in (1,2,3,4,6,8,12,24) if len(b)>=2*h]
    out['base_hours']=max([h for h in windows if v31.span(b.iloc[-2*h:])<=3]+[0]) if windows else None
    out['last_volume_ratio']=safe_ratio(float(b.quote_volume.iloc[-1]),float(b.quote_volume.iloc[-21:-1].median())) if len(b)>=21 else None
    out['return_24h']=float(100*(b.close.iloc[-1]/b.close.iloc[-49]-1)) if len(b)>=49 else None
    return clean(out)


def zone_quality(b,g):
    # This fixed current geometry was known by latest member discovery; exclude its discovery candle.
    q=b[b.close_ms>g['first_seen_ms']]
    complete=bool(len(b) and int(b.close_ms.iloc[0])<=g['first_seen_ms']+STEP)
    if q.empty:return dict(touches=0 if complete else None,last_touch_ms=None,rejection_median_pct=None,quality_complete=complete)
    hit=((q.low<=g['high'])&(q.high>=g['low'])).to_numpy()
    # Count runs separated by at least one full noncontact candle; only observed starts.
    starts=np.flatnonzero(hit & ~np.r_[False,hit[:-1]])
    if hit[0] and not complete:starts=starts[starts!=0]
    ends=np.flatnonzero(hit & ~np.r_[hit[1:],False])
    reactions=[]
    for i in ends:
        # Completed run, first four later closed bars only, no mixed future at right edge.
        w=q.iloc[i+1:i+5]
        if len(w)==4 and not hit[i+1] and i+4<len(q):
            # Stop at next contact; measure departure magnitude on the first outside side.
            outside=w.iloc[:next((j for j,h in enumerate(hit[i+1:i+5]) if h),4)]
            if len(outside):
                if outside.close.iloc[0]>g['high']:reactions.append(max(0.,100*(outside.high.max()/g['high']-1)))
                elif outside.close.iloc[0]<g['low']:reactions.append(max(0.,100*(1-outside.low.min()/g['low'])))
    return dict(touches=int(len(starts)),last_touch_ms=int(q.close_ms.iloc[np.flatnonzero(hit)[-1]]) if hit.any() else None,
                rejection_median_pct=float(np.median(reactions)) if reactions else None,quality_complete=complete)


def room(price,g,all_zones):
    above=[z['low'] for z in all_zones if z['zone_id']!=g['zone_id'] and z['low']>max(price,g['high'])]
    below=[z['high'] for z in all_zones if z['zone_id']!=g['zone_id'] and z['high']<min(price,g['low'])]
    return dict(room_up=100*(min(above)/price-1) if above else None,
                room_down=100*(1-max(below)/price) if below else None)


def observe(prev,t,p,g):
    """Sampled episode. Unknown initialization or gaps cannot generate new contacts."""
    side,d=live.position(p,g)
    near=d<=WATCH
    nxt=dict(t=t,p=p,side=side,d=d,near=near,contact_since=None,entry_side=None,contact_new=False)
    if not prev or t-prev['t']>FRESH or t<prev['t']:
        nxt['label']='CONTACTO_INICIAL' if side=='EN_BANDA' else 'CERCA_INICIAL' if near else 'LEJOS'
        return nxt,nxt['label'],None
    if t==prev['t']:
        return prev,prev.get('label','SIN_CAMBIO'),None
    event=None
    if side=='EN_BANDA':
        if prev['side']!='EN_BANDA':
            nxt.update(contact_since=t,entry_side=prev['side'],contact_new=True)
            label=event='CONTACTO_NUEVO'
        else:
            nxt.update(contact_since=prev['contact_since'],entry_side=prev['entry_side'],contact_new=prev.get('contact_new',False))
            label='CONTACTO_NUEVO' if nxt['contact_since'] is not None and t-nxt['contact_since']<=MIN else 'CONTACTO_PERSISTENTE'
    elif prev['side']=='EN_BANDA':
        label=event='RECHAZO_MUESTREADO' if prev.get('entry_side')==side else 'SALIDA_BANDA'
    elif prev['side']!=side:
        label=event='CRUCE_MUESTREADO'
    elif near and not prev['near']:
        label=event='APROXIMACION_NUEVA'
    elif near:
        label='ACERCANDOSE' if prev['d']-d>.01 else 'ALEJANDOSE' if d-prev['d']>.01 else 'CERCA_ESTABLE'
    else:
        label='LEJOS'
    nxt['label']=label
    return nxt,label,event


def closed_transition(previous,g,bar):
    """Only consecutive closed candles after the identical zone was observed."""
    p=float(previous['close']);c=float(bar['close'])
    crossed='UP' if p<=g['high'] and c>g['high'] else 'DOWN' if p>=g['low'] and c<g['low'] else None
    episode=previous.get('break')
    if episode and bar['t']-episode['t']>240*MIN:episode=None
    if episode:
        up=episode['direction']=='UP'
        if (up and c<=g['high']) or (not up and c>=g['low']):
            return 'FALSA_RUPTURA_CONFIRMADA',None
        if not episode['retested'] and bar['low']<=g['high'] and bar['high']>=g['low']:
            return 'RETEST_CONFIRMADO',dict(episode,retested=True)
    if crossed:return 'RUPTURA_CONFIRMADA_'+crossed,dict(direction=crossed,t=bar['t'],retested=False)
    return None,episode


def frozen_activation(symbol,old,new, breadth=None):
    """V3 focus = highest crossed V2 band from exact prior state. Raw predicates, no cooldown."""
    b=bars(new);prior=old['last_ms'];t=new['last_ms']
    if t-prior!=STEP or len(b)<2 or int(b.close_ms.iloc[-2])!=prior:return None
    if old['segment_ms']!=new['segment_ms']:return None
    p=float(b.close.iloc[-2]);c=float(b.close.iloc[-1])
    hits=[z for z in old['maps'].get('V2',[]) if p<=z['high']<c]
    if not hits:return None
    z=max(hits,key=lambda a:(a['high'],a['memory_id']))
    # Use old retained PRE (contains up to 336 closed bars including prior).
    w=bars(old)
    result=v3.features(w)
    result.update(focus_age_hours=(prior-z['first_seen_ms'])/3600000,
                  signal_return_pct=100*(c/p-1),volume_ratio=safe_ratio(float(b.quote_volume.iloc[-1]),float(w.quote_volume.iloc[-20:].median())) if len(w)>=20 else None)
    e=SimpleNamespace(focus_center=z['center'],focus_low=z['low'],focus_high=z['high'],
                      focus_first_seen_ms=z['first_seen_ms'],return_24h_pct=result['return_24h_pct'])
    result.update(v31.pre_features(w,e))
    # A negative "lost_support" classification is unknown when older history was truncated.
    history_complete=int(w.close_ms.iloc[0])<=z['first_seen_ms']
    behavior_known=history_complete or result['lost_support_pre']
    if not behavior_known:result['behavior']='UNKNOWN'
    # Pandas NaN for missing numeric values, and explicit tri-state for conditions.
    numkeys=('volume_ratio','focus_age_hours','range_6h_pct','atr_ratio_6h','volume_ratio_pre_6h',
             'signal_return_pct','base_hours_3pct','range_ratio_2h')
    for k in numkeys:
        if result.get(k) is None:result[k]=np.nan
    f=pd.DataFrame([result])
    q=v33.cohorts(f)
    matches={r:(len(q[r])>0) for r in v33.RULES}
    if result['behavior']=='UNKNOWN' and matches['VOL4']:
        for r in ('VOL4_RECLAIM','VOL4_CONTINUATION','VOL4_OTHER','NEW_A','NEW_B','NEW_C'):
            matches[r]=None
    # Missing data must not be reported as false just because pandas filters NaN.
    needs={'VOL4':('volume_ratio',),'AGE24':('volume_ratio','focus_age_hours'),
           'BASE3':('volume_ratio','range_6h_pct'),'AGE24_BASE3':('volume_ratio','focus_age_hours','range_6h_pct'),
           'VOL4_CONTRACTION':('volume_ratio','atr_ratio_6h','volume_ratio_pre_6h'),
           'VOL4_RECLAIM':('volume_ratio',),'VOL4_CONTINUATION':('volume_ratio',),'VOL4_OTHER':('volume_ratio',),
           'NEW_A':('volume_ratio',),'NEW_B':('volume_ratio','signal_return_pct'),
           'NEW_C':('volume_ratio','base_hours_3pct')}
    for r,keys in needs.items():
        if any(not np.isfinite(result[k]) for k in keys):matches[r]=None
    def gate(value,pred):
        if matches['NEW_B'] is False:return False
        if matches['NEW_B'] is None or value is None or not np.isfinite(value):return None
        return bool(pred(value))
    matches.update(B_BREADTH_PRE50=gate(breadth,lambda x:x>=50),
                   B_RANGE_RATIO_2H_LE1=gate(result['range_ratio_2h'],lambda x:x<=1),
                   B_BASE_3_4_6=gate(result['base_hours_3pct'],lambda x:x in (3,4,6)),
                   B_SIGNAL_LE3=gate(result['signal_return_pct'],lambda x:x<=3))
    return clean(dict(symbol=symbol,signal_ms=t,focus_id=z['memory_id'],focus=z['center'],first_seen_ms=z['first_seen_ms'],
                      raw_rules=matches,features=result,pre_history_complete=history_complete,breadth_pre=breadth,
                      crossed_count=len(hits),unseen=symbol not in live.v32.PILOT))


class Journal:
    """Persistent sampled observations, restart-safe deduplication. No assumed fills."""
    def __init__(self,path):
        self.db=sqlite3.connect(path,timeout=10)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,symbol TEXT,source TEXT,kind TEXT,
          observed_ms INTEGER,reference_ms INTEGER,price REAL,payload TEXT);
        CREATE TABLE IF NOT EXISTS paths(id TEXT PRIMARY KEY,last_ms INTEGER,hi REAL,lo REAL,n INTEGER,gap INTEGER);
        CREATE TABLE IF NOT EXISTS outcomes(id TEXT,horizon_min INTEGER,status TEXT,
          end_ms INTEGER,return_pct REAL,mfe_up_pct REAL,mae_up_pct REAL,samples INTEGER,
          PRIMARY KEY(id,horizon_min));
        CREATE INDEX IF NOT EXISTS event_symbol ON events(symbol,observed_ms);
        """)
        self.db.commit()

    def add(self,s,source,kind,t,ref,p,payload,key):
        eid=hashlib.sha256(json.dumps([s,source,kind,ref,key],ensure_ascii=False).encode()).hexdigest()
        cur=self.db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?,?)',
                            (eid,s,source,kind,t,ref,p,json.dumps(clean(payload),ensure_ascii=False,allow_nan=False)))
        if cur.rowcount:
            self.db.execute('INSERT INTO paths VALUES(?,?,?,?,?,?)',(eid,t,p,p,1,0))
        return eid

    def update(self,quotes,now):
        # Every active event is sampled once per fresh quote. Gaps remain explicit.
        rows=self.db.execute('SELECT e.id,e.symbol,e.observed_ms,e.price,p.last_ms,p.hi,p.lo,p.n,p.gap FROM paths p JOIN events e ON e.id=p.id').fetchall()
        for eid,s,start,p0,last,hi,lo,n,gap in rows:
            quote=quotes.get(s)
            if quote and quote[0]>last:
                t,p=quote
                # Endpoints are first samples at/after each deadline, <=60s late.
                # Earlier horizons are already frozen; endpoint included in extrema.
                gap=bool(gap or t-last>FRESH)
                hi=max(hi,p);lo=min(lo,p);n+=1;last=t
                self.db.execute('UPDATE paths SET last_ms=?,hi=?,lo=?,n=?,gap=? WHERE id=?',(last,hi,lo,n,int(gap),eid))
            done={r[0] for r in self.db.execute('SELECT horizon_min FROM outcomes WHERE id=?',(eid,))}
            for h in HORIZONS:
                if h in done:continue
                deadline=start+h*MIN
                if quote and last>=deadline and last<=deadline+FRESH and not gap:
                    r=100*(quote[1]/p0-1)
                    self.db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?,?,?,?,?)',
                                    (eid,h,'OK_MUESTREADO',last,r,100*(hi/p0-1),100*(lo/p0-1),n))
                elif now>deadline+FRESH or (last>=deadline and gap):
                    self.db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?,?,?,?,?)',
                                    (eid,h,'COBERTURA_INSUFICIENTE',last,None,None,None,n))
            if now>start+max(HORIZONS)*MIN+FRESH or self.db.execute('SELECT COUNT(*) FROM outcomes WHERE id=?',(eid,)).fetchone()[0]==len(HORIZONS):
                self.db.execute('DELETE FROM paths WHERE id=?',(eid,))
        self.db.commit()

    def recent(self,limit=200):
        return [dict(id=r[0],symbol=r[1],source=r[2],kind=r[3],observed_ms=r[4],reference_ms=r[5],price=r[6],payload=json.loads(r[7]))
                for r in self.db.execute('SELECT * FROM events ORDER BY observed_ms DESC LIMIT ?',(limit,))]

    def stats(self):
        return dict(events=self.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],
                    active=self.db.execute('SELECT COUNT(*) FROM paths').fetchone()[0],
                    horizons=[dict(h=int(h),status=s,n=n) for h,s,n in self.db.execute('SELECT horizon_min,status,COUNT(*) FROM outcomes GROUP BY 1,2')])


class Enricher:
    def __init__(self,source,out):
        self.source=Path(source);self.out=Path(out);self.out.mkdir(parents=True,exist_ok=True)
        self.lock=open(self.out/'worker.lock','a');fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.j=Journal(self.out/'events.sqlite3')
        self.cache={};self.obs={};self.closed={};self.breadths={};self.activations={}
        try:self.expected_symbols=set(live.v32.universe(live.v32.DEFAULT_UNIVERSE))
        except (OSError,ValueError):self.expected_symbols=set()

    def current(self,now):
        try:m=live.readj(self.source/'snapshot.json')
        except (OSError,ValueError):m=None
        cut=live.closed_cut(now)
        if not m or m.get('version')!=live.VERSION or not -5000<=now-m['created_ms']<=max(40000,3000*m['poll_seconds']):
            self.j.update({},now)
            return dict(version=VERSION,created_ms=now,source_ok=False,rows=[],requested=m['requested'] if m else 0,covered=0,stats=self.j.stats(),events=self.j.recent())
        quotes={r['symbol']:(r['quote_ms'],r['price']) for r in m['rows']
                if -5000<=now-r['quote_ms']<=FRESH and r['structure_ms']==cut and r['quote_ms']>=cut}
        # Load only the matching state, once per symbol per cutoff.
        changed={};valid={}
        for s,(t,p) in quotes.items():
            old=self.cache.get(s)
            if old and old['state']['last_ms']==cut:
                valid[s]=old;continue
            try:z=live.readj(self.source/'state'/(s+'.json'))
            except (OSError,ValueError):continue
            if z['last_ms']!=cut:continue
            b=bars(z)
            gmaps={mode:groups(levels) for mode,levels in z['maps'].items()}
            c=dict(state=z,b=b,pre=pre_context(b),maps=gmaps,quality={})
            if old:changed[s]=old
            valid[s]=self.cache[s]=c
        # Breadth only from complete universe at exact cutoff (not changing partial denominator).
        if len(self.expected_symbols)==290 and set(valid)==self.expected_symbols and all(len(c['b'])>=13 for c in valid.values()):
            self.breadths[cut]=100*sum(c['b'].close.iloc[-1]>c['b'].close.iloc[-13] for c in valid.values())/len(valid)
        self.breadths={k:v for k,v in self.breadths.items() if cut-k<=2*STEP}
        self.activations={s:a for s,a in self.activations.items() if a['signal_ms']==cut}
        rows=[];active_obs={}
        for s,c in valid.items():
            t,p=quotes[s]
            old=changed.get(s)
            if old:
                a=frozen_activation(s,old['state'],c['state'],self.breadths.get(cut-STEP))
                if a:
                    self.activations[s]=a
                    self.j.add(s,'V2','ACTIVACION_V3',t,cut,p,a,a['focus_id'])
            for mode,zz in c['maps'].items():
                closest={}
                for g in zz:
                    side,d=live.position(p,g)
                    rank=(d,abs(g['center']/p-1),g['zone_id'])
                    if side not in closest or rank<closest[side][0]:closest[side]=(rank,g['zone_id'])
                selected={v[1] for v in closest.values()}
                for g in zz:
                    key=(s,mode,g['zone_id']);side,d=live.position(p,g);prev=self.obs.get(key)
                    watch=d<=3 or prev is not None
                    chosen=g['zone_id'] in selected
                    if not watch and not chosen:continue
                    n,label,event=observe(prev,t,p,g)
                    if d<=3:active_obs[key]=n
                    if watch:
                        ck=self.closed.get(key)
                        if ck and cut-ck['t']==STEP and old and old['state']['segment_ms']==c['state']['segment_ms']:
                            bar=c['b'].iloc[-1]
                            clabel,ep=closed_transition(ck,g,dict(t=cut,close=float(bar.close),high=float(bar.high),low=float(bar.low)))
                            self.closed[key]=dict(t=cut,close=float(bar.close),**{'break':ep},label=(clabel or ck.get('label')) if ep else clabel)
                            if clabel:self.j.add(s,mode,clabel,t,cut,p,dict(zone_id=g['zone_id'],low=g['low'],high=g['high'],
                                member_ids=[z['memory_id'] for z in g['members']],pre=old['pre'],
                                close_30m=float(bar.close),prior_close=ck['close'],high_30m=float(bar.high),low_30m=float(bar.low)),g['zone_id'])
                        elif not ck or ck['t']!=cut:
                            self.closed[key]=dict(t=cut,close=float(c['b'].close.iloc[-1]),label=None,**{'break':None})
                    if event or chosen:
                        if g['zone_id'] not in c['quality']:c['quality'][g['zone_id']]=zone_quality(c['b'],g)
                        q=c['quality'][g['zone_id']]
                        rr=dict(symbol=s,source=mode,side=side,distance_pct=d,price=p,quote_ms=t,structure_ms=cut,
                                zone_id=g['zone_id'],center=g['center'],low=g['low'],high=g['high'],members=g['members_n'],anchors=g['anchors'],
                                families=' | '.join(g['families']),age_h=(cut-g['first_seen_ms'])/3600000,
                                state=label,contact_since=n.get('contact_since'),closed_state=self.closed.get(key,{}).get('label'),
                                **q,**room(p,g,zz),**c['pre'])
                        if event:self.j.add(s,mode,event,t,t,p,dict(rr,member_ids=[z['memory_id'] for z in g['members']],
                            prior_sample=prev,arrival_side=n.get('entry_side') or (prev['side'] if prev else None)),g['zone_id'])
                        if chosen:rows.append(rr)
        self.obs=active_obs
        self.closed={k:x for k,x in self.closed.items() if k in self.obs}
        self.j.update({s:quotes[s] for s in valid},now)
        return clean(dict(version=VERSION,created_ms=now,source_ok=True,source_created_ms=m['created_ms'],
                          requested=m['requested'],covered=len(valid),cutoff_ms=cut,modes=m['modes'],
                          breadth=self.breadths.get(cut),rows=rows,activations=list(self.activations.values()),
                          stats=self.j.stats(),events=self.j.recent()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',default=str(DEFAULT_IN));p.add_argument('--out',default=str(DEFAULT_OUT))
    p.add_argument('--poll',type=int,default=10)
    a=p.parse_args()
    if a.poll<5:p.error('--poll >= 5')
    if Path(a.source).resolve()==Path(a.out).resolve():p.error('Use separate output')
    r=Enricher(a.source,a.out)
    print('LUX LIVE V1.1: reading existing V1, no API calls',a.source,flush=True)
    try:
        while True:
            m=r.current(live.now_ms());live.writej(r.out/'snapshot.json',m)
            print('V11',m['covered'],'/',m['requested'],'events',m['stats']['events'],flush=True)
            time.sleep(a.poll)
    except KeyboardInterrupt:pass

if __name__=='__main__':main()

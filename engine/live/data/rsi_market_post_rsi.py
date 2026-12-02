"""V3.3.1: immutable per-event Wilder seed and causal POST structural observations."""
import math
import shutil
import sqlite3
import time
from contextlib import closing
from statistics import mean
from engine.live.data.rsi_market_core import TF_MS
from engine.live.data.rsi_market_registry import UPPER, pack, unpack
from engine.live.data.rsi_market_exhaustion import RADIUS, MIN_SEP, MAX_SPAN, MIN_PRICE_PCT, MIN_RSI_DIFF, PLATEAU_TOL, _pivot, _event, _progress

SEED_SCHEMA='''CREATE TABLE IF NOT EXISTS post_rsi_seed (
 event_id TEXT PRIMARY KEY, origin TEXT NOT NULL, payload BLOB NOT NULL);'''
SCHEMA=SEED_SCHEMA+'''CREATE TABLE IF NOT EXISTS post_rsi_followup (
 event_id TEXT PRIMARY KEY, contiguous INTEGER NOT NULL, state TEXT NOT NULL,
 origin TEXT NOT NULL, payload BLOB NOT NULL);'''

def status_key(tf): return f'rsi-market:v331:post-rsi:{tf}:status'

def rsi(g,l): return 50.0 if g==l==0 else (100.0 if l==0 else 100-100/(1+g/l))

def update(g,l,d,p): return ((g*(p-1)+max(0,d))/p,(l*(p-1)+max(0,-d))/p)

def wilder_states(prices,p):
    out=[None]*len(prices)
    if len(prices)<=p: return out
    ds=[b-a for a,b in zip(prices,prices[1:])]
    g=mean(max(0,d) for d in ds[:p]); l=mean(max(0,-d) for d in ds[:p])
    for i in range(p,len(prices)):
        if i>p: g,l=update(g,l,ds[i-1],p)
        out[i]=(g,l)
    return out

def infer_seed(pre,p):
    """Infer absolute gain/loss scale from archived RSI + price deltas.
    Reject unidentifiable, ill-conditioned or inconsistent paths. Not an original seed.
    """
    if len(pre)<3 or any(b.get('rsi') is None or not 0<=b['rsi']<=100 for b in pre): return None
    q=pre[0]['rsi']/100; a=(p-1)/p; decay=1.; G=L=0.; eq=[]
    for old,b in zip(pre,pre[1:]):
        G,L=update(G,L,b['close']-old['close'],p); decay*=a; f=b['rsi']/100
        eq.append((decay*(q-f),f*L-(1-f)*G))
    coef,rhs=max(eq,key=lambda x:abs(x[0]))
    if abs(coef)<1e-5: return None
    scale=rhs/coef
    if not math.isfinite(scale) or scale<=0: return None
    g,l=q*scale,(1-q)*scale
    for old,b in zip(pre,pre[1:]):
        g,l=update(g,l,b['close']-old['close'],p)
        if abs(rsi(g,l)-b['rsi'])>1e-7: return None
    return dict(gain=g,loss=l,close=pre[-1]['close'])

def valid_seed(seed,pre):
    try:
        g,l=seed['gain'],seed['loss']
        return all(math.isfinite(x) and x>=0 for x in (g,l)) and seed['close']==pre[-1]['close'] and abs(rsi(g,l)-pre[-1]['rsi'])<=1e-7
    except (KeyError,TypeError,ValueError): return False

def continue_rsi(event,pre,post,seed):
    if not valid_seed(seed,pre): raise ValueError('Invalid Wilder seed')
    g,l,prev=seed['gain'],seed['loss'],seed['close']; step=TF_MS[event['tf']]; p=event['period']; end=event['confirmed_ms']; out=[]
    for i,b in enumerate(post[:120],1):
        if b['timestamp']+step!=end+i*step: break
        g,l=update(g,l,b['close']-prev,p); prev=b['close']; out.append(dict(b,rsi=rsi(g,l)))
    return out

def observations(event,pre,post,low=15,high=85):
    """Multiple independent facts, not trading outcomes. Confirmation uses closed bars only."""
    if not 0<=low<high<=100: raise ValueError('Invalid thresholds')
    from engine.live.data.rsi_market_quality import pre_series
    pre,_=pre_series(event,pre)
    step=TF_MS[event['tf']]; end=event['confirmed_ms']; upper=event['kind'] in UPPER; anchors=event['anchors']; a,b=anchors[0],anchors[-1]
    path=[]
    for i,x in enumerate(post[:120],1):
        if x['timestamp']+step!=end+i*step or x.get('rsi') is None: break
        path.append(x)
    slope=(b['rsi']-a['rsi'])/(b['rsi_close_ms']-a['rsi_close_ms']); level=lambda t:b['rsi']+slope*(t-b['rsi_close_ms'])
    extreme=lambda v:v>=high if upper else v<=low
    beyond=lambda v,y:v>y if upper else v<y
    rsi_limit=max(x['rsi'] for x in anchors) if upper else min(x['rsi'] for x in anchors)
    price_limit=max(x['price'] for x in anchors) if upper else min(x['price'] for x in anchors)
    prev=pre[-1]['rsi']; line0=level(end); already=0<=line0<=100 and beyond(prev,line0); reentry=None; line_break=None; band_break=None; invalid=None; price_break=None; longest=run=0
    for x in path:
        t=x['timestamp']+step; v=x['rsi']; y=level(t); py=level(t-step)
        if line_break is None and 0<=y<=100 and 0<=py<=100 and not beyond(prev,py) and beyond(v,y): line_break=t
        if band_break is None and 'PLATEAU' in event['kind'] and not beyond(prev,rsi_limit) and beyond(v,rsi_limit): band_break=t
        if reentry is None and not extreme(prev) and extreme(v): reentry=t
        if invalid is None and beyond(v,rsi_limit): invalid=t
        if price_break is None and beyond(x['close'],price_limit): price_break=t
        run=run+1 if extreme(v) else 0; longest=max(longest,run); prev=v
    all_bars=pre+path; rs=[x.get('rsi') for x in all_bars]; pivots=[]; second=[]; levels=[]
    for side in (True,False):
        pts=[]
        for i in range(RADIUS,len(all_bars)-RADIUS):
            p=_pivot(all_bars,rs,i,side,step)
            if p is None: continue
            pts.append(p)
            if p['rsi_close_ms']<=end: continue
            confirm=p['rsi_close_ms']+RADIUS*step
            pivots.append(dict(close_ms=p['rsi_close_ms'],confirmed_ms=confirm,rsi=p['rsi'],side='HIGH' if side else 'LOW'))
            if side==upper and len(pts)>=2:
                x,y=pts[-2:]; diff=x['rsi']-y['rsi'] if side else y['rsi']-x['rsi']
                if x['rsi_close_ms']>=b['rsi_close_ms'] and MIN_SEP<=y['i']-x['i']<=MAX_SPAN and _progress(x,y,side)>=MIN_PRICE_PCT and diff>=MIN_RSI_DIFF:
                    second.append(_event(event['symbol'],event['tf'],event['period'],'BEARISH_DIVERGENCE' if side else 'BULLISH_DIVERGENCE',[x,y],all_bars))
            if len(pts)>=3:
                x,y,z=pts[-3:]; vals=[q['rsi'] for q in (x,y,z)]
                if x['rsi_close_ms']>end and y['i']-x['i']>=MIN_SEP and z['i']-y['i']>=MIN_SEP and z['i']-x['i']<=MAX_SPAN and max(vals)-min(vals)<=PLATEAU_TOL:
                    levels.append(dict(side='RESISTANCE' if side else 'SUPPORT',low=min(vals),high=max(vals),confirmed_ms=confirm,contacts=[dict(close_ms=q['rsi_close_ms'],rsi=q['rsi']) for q in (x,y,z)]))
    return dict(bars=len(path),trendline_already_beyond_at_confirmation=already,trendline_break_ms=line_break,plateau_break_ms=band_break,extreme_at_confirmation=extreme(pre[-1]['rsi']),reentry_ms=reentry,longest_post_extreme_run=longest,max_post_rsi=max((x['rsi'] for x in path),default=None),min_post_rsi=min((x['rsi'] for x in path),default=None),rsi_invalidation_ms=invalid,adverse_price_close_break_ms=price_break,pivots=sorted(pivots,key=lambda p:p['close_ms']),second_divergences=sorted(second,key=lambda e:e['confirmed_ms']),levels=sorted(levels,key=lambda e:e['confirmed_ms']))

class PostRSI:
    def __init__(self,registry,batch=400): self.registry=registry; self.batch=batch
    def advance(self,tf,target,*,limit=None,budget_s=None):
        limit=self.batch if limit is None else min(self.batch,limit)
        if limit<1 or (budget_s is not None and budget_s<=0): raise ValueError("Invalid batch budget")
        started=time.monotonic()
        reg=self.registry
        if shutil.disk_usage(reg.path.parent).free<reg.min_free or reg.size()>=reg.max_bytes: raise OSError('POST RSI paused: storage guard')
        with closing(sqlite3.connect(reg.path,timeout=3)) as c:
            c.row_factory=sqlite3.Row; c.execute('PRAGMA journal_mode=WAL'); c.execute('PRAGMA synchronous=FULL'); c.executescript(SCHEMA)
            c.execute(f'PRAGMA max_page_count={reg.max_bytes//c.execute("PRAGMA page_size").fetchone()[0]}')
            condition='t.tf=? AND t.updated_close_ms<=? AND (f.event_id IS NULL OR t.contiguous>f.contiguous OR t.state!=f.state)'
            query='FROM post_tracking t LEFT JOIN post_rsi_followup f ON f.event_id=t.event_id WHERE '+condition
            with c:
                rows=c.execute('SELECT t.event_id '+query+' ORDER BY CASE WHEN f.event_id IS NULL THEN 0 ELSE 1 END,t.updated_close_ms,t.event_id LIMIT ?',(tf,target,limit)).fetchall()
                counts={}; processed=0
                for row in rows:
                    if processed and budget_s is not None and time.monotonic()-started>=budget_s: break
                    eid=row['event_id']; payload=unpack(c.execute('SELECT payload FROM events WHERE event_id=?',(eid,)).fetchone()[0]); e=payload['event']; pre=payload['evidence']
                    from engine.live.data.rsi_market_lifecycle import read_post
                    tracking,path,_=read_post(c,eid)
                    stored=c.execute('SELECT origin,payload FROM post_rsi_seed WHERE event_id=?',(eid,)).fetchone()
                    if stored: origin,seed=stored['origin'],unpack(stored['payload'])
                    else:
                        seed=infer_seed(pre,e['period']); origin='RECONSTRUCTED_VERIFIED' if seed else 'UNAVAILABLE'
                        c.execute('INSERT OR IGNORE INTO post_rsi_seed VALUES (?,?,?)',(eid,origin,pack(seed)))
                    if seed and valid_seed(seed,pre):
                        series=continue_rsi(e,pre,path,seed); obs=observations(e,pre,series); values=[x['rsi'] for x in series]
                    else: origin='UNAVAILABLE'; values=[]; obs=None
                    c.execute('INSERT INTO post_rsi_followup VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET contiguous=excluded.contiguous,state=excluded.state,origin=excluded.origin,payload=excluded.payload',(eid,tracking['contiguous'],tracking['state'],origin,pack(dict(values=values,observations=obs,thresholds=dict(low=15,high=85)))))
                    counts[origin]=counts.get(origin,0)+1; processed+=1
                pending=c.execute('SELECT COUNT(*) '+query,(tf,target)).fetchone()[0]
        return dict(processed=processed,pending=pending,origins=counts)

def read_followup(conn,event_id,post):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='post_rsi_followup'").fetchone(): return 'PENDING',[]
    row=conn.execute('SELECT * FROM post_rsi_followup WHERE event_id=?',(event_id,)).fetchone()
    if not row: return 'PENDING',[]
    values=unpack(row['payload'])['values']; return row['origin'],[dict(b,rsi=v) for b,v in zip(post,values)]


def live_rsi_from_archive(conn,event,pre,post):
    """Continue exact archived PRE into the actual live POST candles, read-only.
    Never zip persisted RSI values onto a potentially corrected live price path.
    """
    stored=None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='post_rsi_seed'").fetchone():
        stored=conn.execute('SELECT origin,payload FROM post_rsi_seed WHERE event_id=?',(event['event_id'],)).fetchone()
    if stored:
        origin,seed=stored[0],unpack(stored[1])
        if origin in ('ORIGINAL_SEED','RECONSTRUCTED_VERIFIED') and seed and valid_seed(seed,pre):
            return origin,continue_rsi(event,pre,post,seed)
    seed=infer_seed(pre,event['period'])
    if seed and valid_seed(seed,pre):
        return 'RECONSTRUCTED_VERIFIED',continue_rsi(event,pre,post,seed)
    return 'UNAVAILABLE',[]

"""V1.3-B: closed-candle taker flow, NOT order-book or footprint absorption.
USD-M quote volume (USDT universe); never infer aggressive volume from price.
"""
import hashlib, math
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF, MIN, WEEK_ORIGIN

COLS=['open','high','low','close','quote_volume','taker_quote','trades']

def parse_rows(rows, minutes, cutoff, origin=0):
    step=minutes*MIN; valid={}; conflict=set()
    for r in rows:
        try:
            raw=float(r[0]); c=int(raw)+step
            if raw!=int(raw) or (c-origin)%step or c>cutoff or int(r[6])!=c-1:continue
            v=[float(r[i]) for i in (1,2,3,4,7,10,8)]
            if not all(math.isfinite(x) for x in v):continue
            o,h,l,p,q,b,n=v
            if min(o,h,l,p)<=0 or h<max(o,p,l) or l>min(o,p,h) or q<0 or b<0 or b>q or n<0 or n!=int(n):continue
            if c in valid and valid[c]!=v:conflict.add(c)
            valid[c]=v
        except (ValueError,TypeError,IndexError,OverflowError):continue
    for c in conflict:valid.pop(c,None)
    d=pd.DataFrame.from_dict(valid,orient='index',columns=COLS).sort_index();d.index=pd.Index(d.index,dtype='int64',name='close_ms');return d

def aggregate(d,tf,source):
    step=TF[tf]*MIN; origin=WEEK_ORIGIN if tf=='7D' else 0
    if TF[tf]%source or source>TF[tf]:raise ValueError('incompatible interval')
    if d.empty:return d.copy()
    if d.index.has_duplicates or (d.index.to_numpy()%(source*MIN)).any():raise ValueError('source alignment/duplicates')
    k=(d.index.to_numpy()-origin-1)//step*step+step+origin
    g=d.assign(k=k).groupby('k',sort=True)
    a=g.agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),quote_volume=('quote_volume','sum'),taker_quote=('taker_quote','sum'),trades=('trades','sum'),n=('close','size'))
    a=a[a.n==TF[tf]//source].drop(columns='n');a.index.name='close_ms';return a

def features(d):
    q=d.quote_volume; b=d.taker_quote; delta=2*b-q; pressure=100*delta/q.where(q>0)
    rng=d.high-d.low; efficiency=(d.close-d.open).abs()/rng.where(rng>0)
    # Candidate only: strong aggressive imbalance with small candle body/range.
    proxy=(pressure.abs()>=20)&(efficiency<=.25)
    return pd.DataFrame(dict(quote=q,buy=b,delta=delta,pressure=pressure,trades=d.trades,return_pct=100*(d.close/d.open-1),body_efficiency=efficiency,absorption_proxy=proxy),index=d.index).loc[q>0]

def member_id(s):return int.from_bytes(hashlib.sha256(s.encode()).digest()[:8],'big')

def summarize(parts,universe,grid,min_cov=95):
    """Streaming O(grid) accumulator, no symbol x time matrix. Only eligible q>0."""
    n=len(grid); count=np.zeros(n,dtype='int32'); pos=count.copy();neg=count.copy();proxy=count.copy();members=np.zeros(n,dtype='uint64');q=np.zeros(n);buy=q.copy();eq=q.copy();trades=q.copy();btc_q=q.copy();btc_delta=q.copy();btc_present=np.zeros(n,dtype=bool)
    for s,d in parts:
        f=features(d);i=grid.get_indexer(f.index);ok=i>=0;i=i[ok];f=f.iloc[np.flatnonzero(ok)]
        if not len(i):continue
        v=f.pressure.to_numpy();count[i]+=1;pos[i]+=(v>0);neg[i]+=(v<0);proxy[i]+=f.absorption_proxy.to_numpy();members[i]^=np.uint64(member_id(s));q[i]+=f.quote;buy[i]+=f.buy;eq[i]+=v;trades[i]+=f.trades
        if s=='BTCUSDT':btc_q[i]=f.quote;btc_delta[i]=f.delta;btc_present[i]=True
    cov=100*count/len(universe);valid=(cov>=min_cov)&(q>0);delta=2*buy-q;den=np.where(count>0,count,np.nan)
    def mask(x):return np.where(valid,x,np.nan)
    out=pd.DataFrame(dict(configured_symbols=len(universe),valid_symbols=count,coverage_pct=cov,cohort=[f'{x:016x}:{c}' for x,c in zip(members,count)],quote_volume=mask(q),buy_quote=mask(buy),sell_quote=mask(q-buy),delta_quote=mask(delta),buy_share_pct=mask(100*buy/np.where(q>0,q,np.nan)),pressure_pct=mask(100*delta/np.where(q>0,q,np.nan)),equal_pressure_pct=mask(eq/den),buy_participation_pct=mask(100*pos/den),sell_participation_pct=mask(100*neg/den),neutral_participation_pct=mask(100*(count-pos-neg)/den),trades=mask(trades),absorption_candidates=mask(proxy),btc_pressure_pct=np.where(btc_present,100*btc_delta/np.where(btc_q>0,btc_q,np.nan),np.nan),ex_btc_pressure_pct=np.where(valid&btc_present&(q>btc_q),100*(delta-btc_delta)/np.where(q>btc_q,q-btc_q,np.nan),np.nan)),index=grid)
    return out

def cvd(rows,step):
    """CVD from zero at beginning of visible contiguous same-cohort segment.
    Missing bar, coverage or universe change resets; no bridging or backfill.
    """
    out=[];last=None;cohort=None;total=0.;segment=None
    for t,r in rows:
        d=r.get('delta_quote');c=r.get('cohort')
        if d is None or not math.isfinite(float(d)) or not c:
            out.append((None,None));last=None;cohort=None;continue
        if last is None or t-last!=step or c!=cohort:total=0.;segment=t
        total+=float(d);out.append((total,segment));last=t;cohort=c
    return out

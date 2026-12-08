"""Causal, exploratory CVD structures; no execution or L2 inference."""
import numpy as np
import pandas as pd
from pathlib import Path
import json
from engine.live.data.quant_features_orderflow_v14 import STEP, COLUMNS, pair_flow
from engine.live.data.quant_features_orderflow_v15_reconstruct import reconstruct_diagnostic
from engine.live.data.quant_features_orderflow_audit_v14 import archive_snapshot
from engine.live.data.quant_features_footprint_v13 import DAY, daystr, paths
from engine.live.data.rsi_market_history_v351 import load_symbol

EVENT_COLUMNS=['detector','side','known_ms','pivot_ms','prior_ms','segment','price','prior_price','cvd','prior_cvd','rsi','prior_rsi','value','reference','detail']

def window(t,row,show,pre,post):
    t=np.asarray(t,dtype=np.int64);i=int(np.searchsorted(t,int(row.close_ms)));a=int(np.searchsorted(t,int(row.base_ms)))
    if i>=len(t) or a>=len(t) or t[i]!=row.close_ms or t[a]!=row.base_ms or a>i:raise ValueError('Unaligned window')
    return max(0,min(a,i-int(pre)+1)),min(len(t),i+1+(int(post) if show else 0))

def requested_days(first,last,tf):
    return [daystr(d) for d in range((int(first)-tf*STEP)//DAY*DAY,(int(last)-1)//DAY*DAY+DAY,DAY)]

def signature(root,symbol,days):
    return tuple((str(p),p.stat().st_mtime_ns,p.stat().st_size) if p.is_file() else (str(p),0,0) for d in days for p in paths(root,symbol,d))

def load_window(dataset,symbol,expected,root,tf,first,last):
    """No network, no disk outputs. Freeze present archive SHA; reconstruct through visible close only."""
    ds=Path(dataset);plan=json.loads((ds/'plan.json').read_text());grid,meta=load_symbol(ds,plan,symbol)
    if meta['sha256']!=expected:raise ValueError('Dataset differs from parent')
    origin=int(plan['origin_ms']);start=(int(first)-tf*STEP)//DAY*DAY;end=((int(last)-1)//DAY+1)*DAY
    days=requested_days(first,last,tf);arc=archive_snapshot(Path(root),[symbol],days)[symbol]
    # Keep all source candles before visible end; restrict raw processing to requested days.
    # All profiles are per closed candle. Future candles cannot alter earlier CVD.
    grid=grid[:max(0,(int(last)-origin)//STEP)]
    fs,diag=reconstruct_diagnostic(grid,origin,[int(tf)],root,symbol,arc,start,end)
    return fs[int(tf)],diag,arc

def segmented_cvd(flow,tf):
    """Explicit segment IDs; gaps in rows or invalid bars break continuity."""
    t=flow.close_ms.to_numpy(dtype=np.int64)
    if len(t)>1 and np.any(np.diff(t)<=0):raise ValueError('Unordered flow')
    out=np.full((len(t),5),np.nan);acc=0.;seg=0;active=False
    for i,r in enumerate(flow.itertuples(index=False)):
        if i and t[i]-t[i-1]!=tf*STEP:active=False
        if not r.valid or not np.isfinite([r.delta_high,r.delta_low,r.delta_quote]).all():active=False;continue
        if not active:seg+=1;acc=0.;active=True
        out[i]=[acc,acc+r.delta_high,acc+r.delta_low,acc+r.delta_quote,seg];acc+=r.delta_quote
    return pd.DataFrame(out,columns=['open','high','low','close','segment'],index=flow.index)

def align(t,flow,tf):
    """Retain one row for EVERY requested candle, with invalid data NaN."""
    if flow.close_ms.duplicated().any():raise ValueError('Duplicate flow timestamp')
    x=flow.copy().join(segmented_cvd(flow,tf)).set_index('close_ms').reindex(t)
    x.index.name='close_ms';x['valid']=x.valid.eq(True)
    return x.reset_index()

def scan(b,t,aligned,left=2,right=2,max_gap=40):
    """At close i, only pivot i-right can become known. Same-segment comparisons.
    Price-pivot/CVD close divergence independent of RSI; triple uses RSI at same pivots.
    CVD structural levels from its own close pivots; one crossing per level.
    Exhaustion and absorption proxies compare disjoint three-bar windows.
    """
    if min(left,right)<1 or max_gap<left+right:raise ValueError('Invalid pivot configuration')
    t=np.asarray(t,dtype=np.int64);b=np.asarray(b);x=aligned.reset_index(drop=True)
    if len(b)!=len(t) or not np.array_equal(x.close_ms.to_numpy(),t):raise ValueError('Unaligned data')
    seg=x.segment.to_numpy();cv=x.close.to_numpy();dp=x.delta_quote.to_numpy();q=(x.buy_quote+x.sell_quote).to_numpy();rsi=b[:,6];events=[];price_piv={};cvd_piv={};levels={};previous=None
    def emit(name,side,i,j=None,k=None,value=np.nan,ref=np.nan,detail=''):
        j=i if j is None else j
        events.append(dict(detector=name,side=side,known_ms=int(t[i]),pivot_ms=int(t[j]),prior_ms=int(t[k]) if k is not None else None,segment=int(seg[i]),price=float(b[j,1 if side=='SHORT' else 2]),prior_price=float(b[k,1 if side=='SHORT' else 2]) if k is not None else np.nan,cvd=float(cv[j]),prior_cvd=float(cv[k]) if k is not None else np.nan,rsi=float(rsi[j]),prior_rsi=float(rsi[k]) if k is not None else np.nan,value=value,reference=ref,detail=detail))
    def pivot(v,j,i,sign):
        a=sign*v[j-left:i+1]
        return np.isfinite(a).all() and a[left]>=a[:left].max() and a[left]>a[left+1:].max()
    for i in range(len(t)):
        if not np.isfinite(seg[i]) or seg[i]!=previous:
            price_piv.clear();cvd_piv.clear();levels.clear()
        previous=seg[i]
        if not np.isfinite(seg[i]):continue
        # Known levels crossed on subsequent candle closes, not intrabar touches.
        for side,(j,known) in list(levels.items()):
            sign=1 if side=='SHORT' else -1
            if i>known and i-j<=max_gap and sign*cv[i]>sign*cv[j] and sign*cv[i-1]<=sign*cv[j]:
                emit('CVD_STRUCTURAL_BREAK',side,i,i,j,cv[i],cv[j],'break above' if sign==1 else 'break below');del levels[side]
            elif i-j>max_gap:del levels[side]
        j=i-right
        if j>=left and np.all(seg[j-left:i+1]==seg[i]):
            for side,sg,col in [('SHORT',1,1),('LONG',-1,2)]:
                if pivot(b[:,col],j,i,sg):
                    k=price_piv.get(side);emit('PRICE_PIVOT',side,i,j)
                    if k is not None and j-k<=max_gap and sg*(b[j,col]-b[k,col])>0:
                        if sg*(cv[j]-cv[k])<0:
                            emit('PRICE_CVD_DIVERGENCE',side,i,j,k,sg*(cv[j]-cv[k]),0.,'CVD close at price pivots')
                            if np.isfinite([rsi[j],rsi[k]]).all() and sg*(rsi[j]-rsi[k])<0:emit('TRIPLE_DIVERGENCE',side,i,j,k,sg*(rsi[j]-rsi[k]),0.)
                    price_piv[side]=j
                if pivot(cv,j,i,sg):
                    k=cvd_piv.get(side);emit('CVD_PIVOT',side,i,j,value=cv[j]);levels[side]=(j,i)
                    if k is not None and j-k<=max_gap:emit('CVD_TRENDLINE',side,i,j,k,cv[j],cv[k],'confirmed at second pivot; no retroactive signal')
                    cvd_piv[side]=j
        if i>=6 and np.all(seg[i-6:i+1]==seg[i]) and np.isfinite(b[i-6:i+1,3]).all():
            for side,sg in [('SHORT',1),('LONG',-1)]:
                q1=q[i-5:i-2].sum();q2=q[i-2:i+1].sum()
                if min(q1,q2)<=0:continue
                d1=sg*100*dp[i-5:i-2].sum()/q1;d2=sg*100*dp[i-2:i+1].sum()/q2
                p1=sg*100*(b[i-3,3]/b[i-6,3]-1);p2=sg*100*(b[i,3]/b[i-3,3]-1)
                if d1>=5 and d2<=d1-10 and p1>0 and p2<=.8*p1:emit('CVD_EXHAUSTION',side,i,value=d2,ref=d1,detail='3+3 bars: aligned delta falls >=10pp; progress slows')
                if d1>=5 and d2>=max(15,d1+5) and p1>0 and 0<=p2<=.5*p1:emit('DYNAMIC_ABSORPTION_PROXY',side,i,value=p2/d2,ref=p1/d1,detail='3+3 bars: stronger aligned delta, less price progress')
    return pd.DataFrame(events,columns=EVENT_COLUMNS)

def evolution(b,t,x,row):
    """Per-close signed flow/price progress; reconfirmation anchored to original H2.
    Reconfirmation is at confirmed price pivot, never at retrospectively located pivot.
    Requires same uninterrupted CVD segment as reference; reports RSI-only separately.
    """
    t=np.asarray(t);sg=1 if row.direction=='SHORT' else -1;col=1 if sg==1 else 2
    i0=int(np.searchsorted(t,int(row.close_ms)));h2=int(np.searchsorted(t,int(row.h2_ms)))
    if i0>=len(t) or h2>=len(t) or t[i0]!=row.close_ms or t[h2]!=row.h2_ms:raise ValueError('Missing event anchors')
    out=[];last=h2
    for i in range(i0+1,len(t)):
        # 3-bar window ending now; aligned delta share, signed close progress per 10pp.
        d=p=eff=np.nan
        if i>=3 and pd.notna(x.segment.iloc[i]) and x.segment.iloc[i-3:i+1].eq(x.segment.iloc[i]).all():
            w=x.iloc[i-2:i+1];q=(w.buy_quote+w.sell_quote).sum()
            if q>0:
                d=sg*100*w.delta_quote.sum()/q;p=sg*100*(b[i,3]/b[i-3,3]-1);eff=p*10/d if d>=1 else np.nan
        label='';pivot_ms=None;j=i-2
        if j>last and j-2>=0 and t[j]>row.close_ms:
            a=sg*b[j-2:i+1,col]
            if np.isfinite(a).all() and a[2]>=a[:2].max() and a[2]>a[3:].max() and sg*(b[j,col]-b[last,col])>0:
                same=pd.notna(x.segment.iloc[j]) and x.segment.iloc[last]==x.segment.iloc[j] and x.segment.iloc[i]==x.segment.iloc[j]
                rr=np.isfinite([b[j,6],b[last,6]]).all() and sg*(b[j,6]-b[last,6])<0
                cc=bool(same and sg*(x.close.iloc[j]-x.close.iloc[last])<0)
                label=('TRIPLE' if rr and cc else 'RSI_ONLY' if rr and same else 'RSI_CVD_UNKNOWN' if rr else 'CVD_ONLY' if cc else 'NEW_EXTREME_CVD_UNKNOWN' if not same else 'NEW_EXTREME')
                pivot_ms=int(t[j]);last=j
        out.append(dict(close_ms=int(t[i]),aligned_delta_pct_3=d,aligned_price_pct_3=p,efficiency_pct_per_10pp=eff,reconfirmation=label,pivot_ms=pivot_ms))
    return pd.DataFrame(out,columns=['close_ms','aligned_delta_pct_3','aligned_price_pct_3','efficiency_pct_per_10pp','reconfirmation','pivot_ms'])

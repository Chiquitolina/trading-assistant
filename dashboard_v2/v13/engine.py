"""Causal sample construction; all time values UTC ms. No model or strategy execution."""
from pathlib import Path
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
START=int(pd.Timestamp('2026-09-02',tz='UTC').timestamp()*1000)
SPLIT=int(pd.Timestamp('2026-10-17',tz='UTC').timestamp()*1000)
END=int(pd.Timestamp('2026-12-01',tz='UTC').timestamp()*1000)
HORIZONS=(15,60)
FEATURES=['ret15','ret60','er15','vol15','vol60','quote15','quote60','quote240','rvol15','imb15','imb60','accel60']
def features(d):
    f=pd.DataFrame(index=d.index)
    c=d.close; r=np.log(c).diff(); q=d.quote; tk=d.taker_quote
    for w in (15,60,240):
        f[f'quote{w}']=q.rolling(w).sum()
        if w==240:continue
        f[f'ret{w}']=100*(c/c.shift(w)-1)
        f[f'vol{w}']=100*np.sqrt(r.pow(2).rolling(w).sum())
        f[f'imb{w}']=2*tk.rolling(w).sum()/f[f'quote{w}'].replace(0,np.nan)-1
    f['er15']=r.rolling(15).sum().abs()/r.abs().rolling(15).sum().replace(0,np.nan)
    f['rvol15']=f.quote15/(q.shift(15).rolling(240).mean()*15).replace(0,np.nan)
    f['accel60']=f.quote60/f.quote60.shift(15).replace(0,np.nan)
    return f
def build_symbol(d,symbol,kind):
    out=[]
    d=d.sort_values('time').reset_index(drop=True)
    if d.time.duplicated().any():raise ValueError('Duplicate minute')
    for _,g in d.groupby(d.time.diff().ne(60000).cumsum()):
        g=g.reset_index(drop=True)
        if len(g)<316:continue
        f=features(g); t=g.time.to_numpy()+60000; close=g.close.to_numpy()
        # Full 255m causal history needed for rvol; strict eligibility across contiguous segments.
        i=np.flatnonzero((t%900000==0)&(t>START)&(t<END)&(g.trades.to_numpy()>0)&np.isfinite(f[FEATURES].to_numpy()).all(1))
        for h in HORIZONS:
            j=i[(i+h<len(g))]
            # Do not carry any labels across the chronological split.
            j=j[(t[j]+h*60000<=np.where(t[j]<SPLIT,SPLIT,END))]
            if not len(j):continue
            hi=np.max(sliding_window_view(g.high.to_numpy(),h)[j+1],axis=1)
            lo=np.min(sliding_window_view(g.low.to_numpy(),h)[j+1],axis=1)
            ref=close[j]
            a=f.iloc[j][FEATURES].reset_index(drop=True)
            a['symbol']=symbol;a['type']=kind;a['available_at']=t[j];a['horizon']=h
            a['label_available_at']=t[j]+h*60000
            a['return_pct']=100*(close[j+h]/ref-1);a['up_pct']=100*(hi/ref-1);a['down_pct']=100*(lo/ref-1);a['range_pct']=100*(hi-lo)/ref
            a['signed_ret']=a.return_pct*np.sign(a.ret15)
            a['continuation']=(a.return_pct*a.ret15>0);a['reversal']=(a.return_pct*a.ret15<0)
            a['split']=np.where(t[j]<SPLIT,'explore','check')
            a['day']=pd.to_datetime(t[j],unit='ms',utc=True).strftime('%Y-%m-%d')
            out.append(a)
    return pd.concat(out,ignore_index=True) if out else pd.DataFrame()
def causal_snapshots(d,symbol,kind):
    """Separate complete observable snapshots from label eligibility."""
    out=[]
    d=d.sort_values('time').reset_index(drop=True)
    for _,g in d.groupby(d.time.diff().ne(60000).cumsum()):
        g=g.reset_index(drop=True);f=features(g);t=g.time.to_numpy()+60000
        i=np.flatnonzero((t%900000==0)&(t>START)&(t<=END)&(g.trades.to_numpy()>0)&np.isfinite(f[FEATURES].to_numpy()).all(1))
        if len(i):
            a=f.iloc[i][FEATURES].reset_index(drop=True);a['available_at']=t[i];a['symbol']=symbol;a['type']=kind;out.append(a)
    return pd.concat(out,ignore_index=True) if out else pd.DataFrame()
def context(s):
    """Cross-section is computed from OBSERVABLE snapshots, not samples with future labels."""
    if s.empty:return s
    s=s.sort_values(['available_at','symbol']).copy()
    g=s.groupby('available_at')
    s['panel_n']=g.symbol.transform('size')
    # ties broken lexicographically, only for fixed top-k. percentile rank uses average ties.
    s['rank']=g.quote60.rank(method='first',ascending=False)
    s['rank_pct']=g.quote60.rank(pct=True)
    s['breadth']=s.ret60.gt(0).groupby(s.available_at).transform('mean')
    s['dispersion']=g.ret60.transform('std')
    btc=s.loc[s.symbol.eq('BTCUSDT'),['available_at','ret60']].rename(columns={'ret60':'btc_ret60'})
    s=s.merge(btc,on='available_at',how='left').sort_values(['symbol','available_at'])
    g=s.groupby('symbol')
    top=s['rank'].le(10)
    prior=g['rank'].shift(1)
    valid=s.available_at-g.available_at.shift(1)==900000
    s['new_top10']=top & prior.gt(10)&valid
    s['persist_top10']=top
    for k in (1,2,3):
        s['persist_top10'] &= (g['rank'].shift(k)<=10)&(s.available_at-g.available_at.shift(k)==900000*k)
    return s
def load_symbol(root,symbol):
    files=sorted((Path(root)/'raw'/('symbol='+symbol)).glob('month=*/data.parquet'))
    return pd.concat([pd.read_parquet(p) for p in files],ignore_index=True) if files else pd.DataFrame()
CONDITIONS={
 'ER alta':lambda d:d.er15>=.6,'ER baja':lambda d:d.er15<=.2,
 'RVOL >=2':lambda d:d.rvol15>=2,'Flow quintil superior':lambda d:d.rank_pct>.8,
 'Flow Top10':lambda d:d['rank']<=10,'Entrada Top10':lambda d:d.new_top10,
 'Persistencia Top10 4':lambda d:d.persist_top10,
 'Taker comprador':lambda d:d.imb15>=.2,'Taker vendedor':lambda d:d.imb15<=-.2,
 'Aceleración quote60':lambda d:d.accel60>=1.5,'Vol alta':lambda d:d.vol15>=.5,
 'Vol baja':lambda d:d.vol15<.2,'Breadth alta':lambda d:d.breadth>=.7,
 'Breadth baja':lambda d:d.breadth<=.3,'BTC alineado':lambda d:d.btc_ret60*d.ret15>0,
 'BTC opuesto':lambda d:d.btc_ret60*d.ret15<0,
}

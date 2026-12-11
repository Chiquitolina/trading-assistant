"""Read-only historical context provider. UTC exclusive candle closes, no Redis.
Native aggregation, Wilder RSI, BTC velocity/correlation and V1 4h regime.
Breadth on closed candle returns follows Reaction semantics; no gap bridging.
"""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import aggregate, wilder
from reaction_lab_btc_velocity_reference import BTCVelocityContextService
from reaction_lab_btc_correlation_reference import BTCCorrelationAnalyzer
from dashboard.analytics import candidate_v1_market_regime as regime
from reaction_lab_context import infer_market_alignment

STEP=60000
TFS=(5,15,30,60,240)
PERIODS=(6,9,14,21)
BTC='BTCUSDT'

@dataclass
class Bars:
    values: np.ndarray
    ends: np.ndarray
    def index(self, ts):
        return int(np.searchsorted(self.ends,ts,side='right')-1)
    def tail(self, ts, count):
        i=self.index(ts)
        if i<0: return []
        a=max(0,i-count+1); v=self.values[a:i+1]; e=self.ends[a:i+1]
        bad=np.flatnonzero(~np.isfinite(v[:,:6]).all(axis=1))
        if len(bad): v=v[bad[-1]+1:];e=e[bad[-1]+1:]
        return [dict(timestamp=int(t-(self.ends[1]-self.ends[0])) if len(self.ends)>1 else int(t),close=float(r[3]),volume=float(r[4]),quoteVolume=float(r[5])) for r,t in zip(v,e)]

class AsOfBuffer:
    def __init__(self, series, ts): self.series=series; self.ts=int(ts)
    def get_candles(self,symbol,timeframe,as_of_ts=None):
        tf={'1m':1,'5m':5,'15m':15,'30m':30,'1h':60,'4h':240}[timeframe]
        if as_of_ts is not None and int(as_of_ts)>self.ts: raise ValueError('Future request')
        b=self.series.get((symbol,tf))
        if b is None:return []
        return b.tail(self.ts if as_of_ts is None else int(as_of_ts), 400 if tf==1 else 100)


def at(b, ts, arr):
    idx=np.searchsorted(b.ends,ts,side='right')-1
    out=np.full(len(ts),np.nan); ok=idx>=0; out[ok]=arr[idx[ok]]
    return out


def returns(close, lag=1):
    """Contiguous lag+1 closes required, not merely finite endpoints."""
    c=np.asarray(close,float); out=np.full(len(c),np.nan)
    if len(c)<=lag:return out
    bad=np.r_[0,np.cumsum(~np.isfinite(c)|(c<=0))]
    ok=(bad[lag+1:]-bad[:-(lag+1)])==0
    i=np.flatnonzero(ok)+lag
    out[i]=100*(c[i]/c[i-lag]-1)
    return out


def warmed_rsi(close,p):
    """Use native gap-reset Wilder. Require at least max(50,5*p) closes in run."""
    c=np.asarray(close); x=wilder(c,p); valid=np.isfinite(c)&(c>0)
    idx=np.arange(len(c)); since=idx-np.maximum.accumulate(np.where(valid,-1,idx))
    x[since<max(50,5*p)]=np.nan
    return x


def cross_section(matrix,min_coverage=.8):
    n=np.isfinite(matrix).sum(axis=0); coverage=n/matrix.shape[0]
    with np.errstate(divide='ignore',invalid='ignore'):
        breadth=100*(matrix>0).sum(axis=0)/n
    median=np.full(matrix.shape[1],np.nan)
    ok=(n>0)&(coverage>=min_coverage)
    if ok.any():median[ok]=np.nanmedian(matrix[:,ok],axis=0)
    breadth[~ok]=np.nan
    return breadth,median,n,coverage*100


def native_regime(series,universe,ts,min_coverage):
    """Canonical V1 snapshot uses 43 contiguous completed 4h bars, quote volume only."""
    boundary=(ts//(240*STEP)-1)*240*STEP
    hist={}
    for s in universe:
        b=series[(s,240)]; rows=b.tail(ts,43)
        if len(rows)==43 and rows[-1]['timestamp']==boundary and all(r['quoteVolume']>0 for r in rows):
            hist[s]=(rows,{r['timestamp']:i for i,r in enumerate(rows)})
    frame=regime._build_boundary_snapshot(boundary,hist,universe,None,42,3,regime._universe_signature(universe))
    n=len(frame)
    if not n or n/len(universe)<min_coverage: return {},n
    return frame.set_index('symbol').to_dict('index'),n

FEATURES={}
def define(name, family, unit, formula):FEATURES[name]=dict(family=family,unit=unit,formula=formula)
for tf in TFS:
    suffix=f'{tf}m'
    define(f'ctx_market_breadth_{suffix}','breadth','%','positive closed TF returns / valid symbols, including BTC')
    define(f'ctx_market_median_{suffix}','breadth','%','median closed TF returns across valid symbols')
    define(f'ctx_btc_bar_return_{suffix}','btc','%','last closed TF close / previous close - 1')
    define(f'ctx_symbol_bar_return_{suffix}','relative_strength','%','last closed TF close / previous close - 1')
    define(f'ctx_relative_btc_{suffix}','relative_strength','percentage points','symbol TF return minus BTC TF return')
    define(f'ctx_relative_market_{suffix}','relative_strength','percentage points','symbol TF return minus universe median TF return')
    for p in PERIODS:
        for who in ('symbol','btc'):
            define(f'ctx_{who}_rsi{p}_{suffix}','rsi_mtf','RSI points',f'Wilder RSI({p}) on closed TF prices; at least {max(50,5*p)} consecutive closes')
for lag in (5,15,30,60,240):define(f'ctx_btc_rolling_return_{lag}m','btc','%','BTC return over trailing exact 1m closes, no gaps')
for tf in ('5m','15m'):
    for name,unit,formula in [('correlation','ratio','native Pearson correlation of 96 aligned consecutive returns'),('beta','ratio','native covariance(symbol,BTC)/variance(BTC)'),('residual_move_pct','%','native symbol move - beta * BTC move, 1h')]:
        define(f'ctx_btc_{name}_{tf}','btc_relation',unit,formula)
for name,unit in [('relative_volume_4h','ratio'),('return_rank_pct_4h','percentile'),('volume_rank_pct_4h','percentile'),('market_breadth_4h','%')]:
    define('ctx_regime_'+name,'regime',unit,'canonical Candidate V1 4h snapshot, previous 42 quote-volume bars')


def build_context(events,universe,origin,load,min_coverage=.8):
    """Consumes only identity columns; returns same row order, never outcomes."""
    universe=list(universe)
    if len(set(universe))!=len(universe) or BTC not in universe or not set(events.symbol)<=set(universe):raise ValueError('Invalid frozen universe')
    ts=events.close_ms.to_numpy(dtype=np.int64)
    if np.any(ts%STEP) or np.any(ts<origin):raise ValueError('Invalid event clock')
    unique,inv=np.unique(ts,return_inverse=True); n=len(events)
    out=pd.DataFrame(index=events.index); series={}; btc_values={}; cross={tf:np.full((len(universe),len(unique)),np.nan) for tf in TFS}
    sym_values={tf:np.full(n,np.nan) for tf in TFS}; by_symbol=events.groupby('symbol',sort=False).indices
    for k,s in enumerate(universe):
        grid=load(s); ix=by_symbol.get(s,np.array([],dtype=int))
        if s==BTC:
            a,e=aggregate(grid,origin,1); b=Bars(a,e);series[(s,1)]=b
            for lag in (5,15,30,60,240):out[f'ctx_btc_rolling_return_{lag}m']=at(b,ts,returns(a[:,3],lag))
        for tf in TFS:
            a,e=aggregate(grid,origin,tf); b=Bars(a,e); r=returns(a[:,3]); cross[tf][k]=at(b,unique,r)
            # All 4h bars for native regime; only target symbols/BTC on other TFs.
            if tf==240 or (tf in (5,15) and (len(ix) or s==BTC)):series[(s,tf)]=b
            if len(ix):
                sym_values[tf][ix]=at(b,ts[ix],r)
                for p in PERIODS:
                    col=f'ctx_symbol_rsi{p}_{tf}m'
                    if col not in out:out[col]=np.nan
                    out.iloc[ix,out.columns.get_loc(col)]=at(b,ts[ix],warmed_rsi(a[:,3],p))
            if s==BTC:
                btc_values[tf]=at(b,ts,r)
                for p in PERIODS:out[f'ctx_btc_rsi{p}_{tf}m']=at(b,ts,warmed_rsi(a[:,3],p))
        if (k+1)%50==0:print(f'CONTEXT historical symbols {k+1}/{len(universe)}',flush=True)
    for tf in TFS:
        su=f'{tf}m'; br,med,count,cov=cross_section(cross[tf],min_coverage)
        out['ctx_market_breadth_'+su]=br[inv];out['ctx_market_median_'+su]=med[inv];out['market_valid_'+su]=count[inv];out['market_coverage_'+su]=cov[inv]
        out['ctx_symbol_bar_return_'+su]=sym_values[tf];out['ctx_btc_bar_return_'+su]=btc_values[tf]
        out['ctx_relative_btc_'+su]=sym_values[tf]-btc_values[tf];out['ctx_relative_market_'+su]=sym_values[tf]-med[inv]
        out['context_close_'+su]=(ts//(tf*STEP))*(tf*STEP)
    velocities={};corrs={}; regimes={}; extra=[]
    velocity=BTCVelocityContextService()
    for i,(s,t,side) in enumerate(zip(events.symbol,ts,events.direction)):
        buf=AsOfBuffer(series,t)
        if t not in velocities:velocities[t]=velocity.evaluate(buf,as_of_ts=int(t))
        v=velocities[t]; rel=velocity.evaluate_trade_relationship(v,side)
        row={'btc_velocity_state':v.state,'btc_direction_alignment':v.direction_alignment,'btc_trade_alignment':rel['btc_trade_alignment'], 'market_alignment_15m':infer_market_alignment(side, None if pd.isna(out['ctx_market_breadth_15m'].iloc[i]) else out['ctx_market_breadth_15m'].iloc[i],None if pd.isna(out['ctx_btc_bar_return_15m'].iloc[i]) else out['ctx_btc_bar_return_15m'].iloc[i])}
        for tf,tfmin in [('5m',5),('15m',15)]:
            key=(s,tf,t//(tfmin*STEP));
            if key not in corrs:
                if s==BTC:metrics={}
                else:
                    analyzer=BTCCorrelationAnalyzer(buf)
                    cfg=analyzer.DEFAULT_CONFIG[tf]
                    metrics=analyzer._analyze_timeframe(s,tf,**cfg)
                corrs[key]=metrics
            for field in ('correlation','beta','residual_move_pct'):row[f'ctx_btc_{field}_{tf}']=corrs[key].get(field,np.nan)
        boundary=t//(240*STEP)*240*STEP
        if boundary not in regimes:regimes[boundary]=native_regime(series,universe,int(boundary),min_coverage)
        reg,count=regimes[boundary]; r=reg.get(s,{})
        row['regime_valid_4h']=count;row['regime_coverage_4h']=100*count/len(universe)
        for field in ('relative_volume_4h','return_rank_pct_4h','volume_rank_pct_4h','market_breadth_4h'):row['ctx_regime_'+field]=r.get(field,np.nan)
        extra.append(row)
        if (i+1)%1000==0:print(f'CONTEXT episodes {i+1}/{n}',flush=True)
    out=pd.concat([out,pd.DataFrame(extra,index=events.index)],axis=1)
    out['context_asof_ms']=ts
    return out

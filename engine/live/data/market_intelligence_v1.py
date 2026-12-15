"""Universal historical market context, independent of trading/execution.
All times are UTC exclusive candle close boundaries (milliseconds).
Input: explicit open/close timestamp convention, complete source candles.
"""
from pathlib import Path
import argparse, json
import numpy as np
import pandas as pd

TF={'5m':5,'15m':15,'30m':30,'1h':60,'4h':240,'1D':1440,'7D':10080}
MIN=60000
WEEK_ORIGIN=4*1440*MIN # 1970-01-05 Monday UTC
BASELINE=42


def load_bars(path, minutes=1, timestamp='close_ms'):
    d=pd.read_csv(path)
    if timestamp not in d: raise ValueError(f'{path}: missing {timestamp}')
    q=next((x for x in ('quote_volume','quoteVolume','quote_asset_volume') if x in d),None)
    if q is None: raise ValueError(f'{path}: require actual quote volume')
    d=d[[timestamp,'open','high','low','close','volume',q]].rename(columns={timestamp:'close_ms',q:'quote_volume'})
    t=pd.to_numeric(d.close_ms,errors='raise').to_numpy()
    if not np.isfinite(t).all() or (t%1!=0).any(): raise ValueError('invalid timestamp')
    d['close_ms']=t.astype('int64')+(minutes*MIN if timestamp!='close_ms' else 0)
    d=d.sort_values('close_ms').reset_index(drop=True)
    a=d[['open','high','low','close','volume','quote_volume']].to_numpy(float)
    if (d.close_ms% (minutes*MIN)).any() or d.close_ms.duplicated().any(): raise ValueError(f'{path}: alignment/duplicates')
    if not np.isfinite(a).all() or (a[:,:4]<=0).any() or (a[:,4:]<0).any() or (a[:,1]<a[:,:4].max(axis=1)).any() or (a[:,2]>a[:,:4].min(axis=1)).any(): raise ValueError(f'{path}: invalid OHLCV')
    return d


def aggregate(d, tf, source_minutes=1):
    m=TF[tf]; step=m*MIN
    if m%source_minutes: raise ValueError('incompatible source interval')
    origin=WEEK_ORIGIN if tf=='7D' else 0
    t=d.close_ms.to_numpy(np.int64)
    key=((t-origin-1)//step+1)*step+origin
    g=d.assign(boundary=key).groupby('boundary',sort=True)
    b=g.agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum'),quote_volume=('quote_volume','sum'),n=('close_ms','size'))
    b=b[b.n==m//source_minutes].drop(columns='n')
    b.index.name='close_ms'
    return b


def primitives(b, tf):
    # Reindex to complete grid; any gap invalidates the previous-42 baseline.
    step=TF[tf]*MIN
    if b.empty: return pd.DataFrame(columns=['return_pct','relative_volume','price'],index=pd.Index([],name='close_ms',dtype='int64'))
    b=b.reindex(pd.Index(np.arange(b.index.min(),b.index.max()+step,step),name='close_ms'))
    # Original uses quote volume when positive, otherwise volume * close.
    q=b.quote_volume.where(b.quote_volume>0,b.volume*b.close).where(lambda x:x>0)
    med=q.shift(1).rolling(BASELINE,min_periods=BASELINE).median()
    return pd.DataFrame({'return_pct':((b.close/b.close.shift(1)-1)*100).round(4),'relative_volume':(q/med).round(4),'price':b.close})


def ranks(v):
    n=v.notna().sum(axis=1)
    r=v.rank(axis=1,method='average').sub(1).div((n-1).replace(0,np.nan),axis=0)*100
    return r.mask(v.notna() & pd.DataFrame(np.broadcast_to(n.eq(1).to_numpy()[:,None],v.shape),index=v.index,columns=v.columns),100).round(4)


def collective(parts, universe, min_coverage=95.):
    # Fixed supplied universe, explicitly NOT a survivorship-free historical catalog.
    if not parts: return pd.DataFrame()
    r=pd.concat({s:p.return_pct for s,p in parts.items()},axis=1).sort_index()
    v=pd.concat({s:p.relative_volume for s,p in parts.items()},axis=1).reindex(r.index)
    valid=r.notna() & v.notna(); r=r.where(valid); v=v.where(valid)
    n=valid.sum(axis=1); denom=n.replace(0,np.nan)
    rr,vr=ranks(r),ranks(v)
    pos=(r>0).sum(axis=1); neg=(r<0).sum(axis=1)
    out=pd.DataFrame({'valid_symbols':n,'configured_symbols':len(universe),'coverage_pct':100*n/len(universe),'positive_symbols':pos,'negative_symbols':neg,'flat_symbols':n-pos-neg,'breadth':100*pos/denom,'median_return_pct':r.median(axis=1),'median_relative_volume':v.median(axis=1),'high_volume_weakness_pct':100*((rr<=20)&(vr>=80)).sum(axis=1)/denom,'high_volume_leadership_pct':100*((rr>=80)&(vr>=80)).sum(axis=1)/denom,'negative_high_volume_pct':100*((r<0)&(v>=1.5)).sum(axis=1)/denom})
    out['breadth_ex_btc']=100*(r.drop(columns=['BTCUSDT'],errors='ignore')>0).sum(axis=1)/r.drop(columns=['BTCUSDT'],errors='ignore').notna().sum(axis=1).replace(0,np.nan)
    # A previous snapshot is valid only if the grid and coverage are present.
    ok=out.coverage_pct>=min_coverage
    for c in ['breadth','median_return_pct','median_relative_volume','high_volume_weakness_pct','high_volume_leadership_pct','negative_high_volume_pct','breadth_ex_btc']: out[c]=out[c].where(ok)
    out['breadth_delta_pp']=out.breadth.diff()
    return out


def btc_context(btc):
    c=btc.set_index('close_ms').close
    # no forward fill; exact endpoints, with complete windows enforced.
    full=c.reindex(pd.Index(np.arange(c.index.min(),c.index.max()+MIN,MIN),name='close_ms'))
    out=pd.DataFrame({'btc_price':full})
    for h,m in [('1h',60),('4h',240),('24h',1440),('7d',10080)]:
        complete=full.notna().rolling(m+1,min_periods=m+1).sum()==m+1
        out['btc_return_'+h]=((full/full.shift(m)-1)*100).where(complete)
    return out


def label(row):
    """Descriptive research labels, not a validated strategy decision."""
    r,b,v=row.get('btc_return_24h'),row.get('breadth'),row.get('negative_high_volume_pct')
    if any(pd.isna(x) for x in (r,b,v)): return 'UNKNOWN / insufficient context'
    if r<=-3 and b<30 and v>=30: return 'BEARISH EXPANSION'
    if r>=3 and b>70 and row.get('median_relative_volume',0)>=1: return 'BULLISH EXPANSION'
    if r<=-3 and row.get('breadth_delta_pp',0)>10: return 'BEARISH RECOVERY'
    return 'MIXED / TRANSITION'


def asof_snapshot(frame, timestamp_ms, tf):
    """No stale fallback across a missing boundary."""
    step=TF[tf]*MIN; origin=WEEK_ORIGIN if tf=='7D' else 0
    t=(int(timestamp_ms)-origin)//step*step+origin
    if t not in frame.index: return None
    return frame.loc[t].to_dict()


def build(btc, market_paths, universe, out, source_minutes=5, timestamp='close_ms', min_coverage=95.):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    context=btc_context(btc)
    parts={tf:{} for tf in TF}; errors={}
    for s,p in sorted(market_paths.items()):
        if s not in universe or s=='BTCUSDT': continue
        try:
            d=load_bars(p,source_minutes,timestamp)
            for tf in TF: parts[tf][s]=primitives(aggregate(d,tf,source_minutes),tf)
        except (ValueError,KeyError,OSError) as e: errors[s]=str(e)
    for tf,m in TF.items():
        b=aggregate(btc,tf); p=primitives(b,tf)
        a=b.join(p[['return_pct','relative_volume']]).join(context)
        if 'BTCUSDT' in universe: parts[tf]['BTCUSDT']=p
        co=collective(parts[tf],universe,min_coverage)
        if not co.empty: a=a.join(co)
        a['global_regime']=a.apply(label,axis=1)
        a['short_climax_gate']=np.where(a.btc_return_24h.isna(),'UNKNOWN',np.where(a.btc_return_24h<=-3,'ELIGIBLE_RESEARCH','BLOCKED_RESEARCH'))
        a.to_csv(out/f'{tf}.csv.gz',compression='gzip')
    meta={'schema':'market_intelligence_v1','universe':sorted(universe),'universe_mode':'fixed research list; survivorship bias not resolved','min_coverage_pct':min_coverage,'baseline_candles':42,'source_minutes_market':source_minutes,'loaded_market_symbols':sorted(set(parts['5m'])),'errors':errors,'btc_start_ms':int(btc.close_ms.min()),'btc_end_ms':int(btc.close_ms.max()),'timeframes':TF,'regime_status':'exploratory, no production permission'}
    (out/'manifest.json').write_text(json.dumps(meta,indent=2))
    return meta


def main():
    a=argparse.ArgumentParser();a.add_argument('--btc',required=True);a.add_argument('--universe',required=True);a.add_argument('--market-dir');a.add_argument('--market-minutes',type=int,choices=[1,5],default=5);a.add_argument('--market-timestamp',choices=['close_ms','timestamp','open_ms'],default='close_ms');a.add_argument('--out',required=True);a.add_argument('--min-coverage',type=float,default=95);args=a.parse_args()
    uni=set(Path(args.universe).read_text().split());assert 'BTCUSDT' in uni and 0<args.min_coverage<=100
    paths={}
    if args.market_dir:
        for p in sorted(Path(args.market_dir).glob('*.csv*')):
            s=p.name.split('.')[0].removesuffix('_1m').removesuffix('_5m')
            if s in paths: raise ValueError(f'duplicate source {s}')
            paths[s]=p
    meta=build(load_bars(args.btc),paths,uni,args.out,args.market_minutes,args.market_timestamp,args.min_coverage)
    print('MI_V1_COMPLETE',len(meta['loaded_market_symbols']),len(uni),'symbols',len(TF),'TFs')

if __name__=='__main__': main()

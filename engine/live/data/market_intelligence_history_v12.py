"""Historical replay on a fixed universe. One timeframe at a time; bounded rank batches.
Uses official archive files verified by archive_v12 (or separately audited CSVs).
Reconstructed candle-close context, NOT observed LIVE snapshots.
"""
import argparse,json,warnings
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF,MIN,load_bars,aggregate,primitives,collective,label
from engine.live.data.market_intelligence_live_v11 import boundary

FIELDS=['open','high','low','close','volume','quote_volume']

def merge_btc(archive,ref):
    if archive is None:return ref
    a=archive.set_index('close_ms');b=ref.set_index('close_ms');ix=a.index.intersection(b.index)
    if len(ix) and not np.allclose(a.loc[ix,FIELDS],b.loc[ix,FIELDS],rtol=1e-7,atol=1e-6):raise ValueError('BTC archive differs from original BTC reference; investigate before replay')
    return pd.concat([a.loc[~a.index.isin(b.index)],b]).sort_index().reset_index()

def hourly_context(b):
    h=aggregate(b,'1h',5).close
    if h.empty:return pd.DataFrame(columns=['btc_rolling_close_ms','btc_return_1h','btc_return_4h','btc_return_24h','btc_return_7d'])
    h=h.reindex(np.arange(h.index.min(),h.index.max()+3600000,3600000));o=pd.DataFrame(index=h.index);o['btc_rolling_close_ms']=h.index
    for k,n in [('1h',1),('4h',4),('24h',24),('7d',168)]:o['btc_return_'+k]=(100*(h/h.shift(n)-1)).where(h.notna().rolling(n+1,min_periods=n+1).sum()==n+1)
    return o

def collective_batched(parts,universe,grid,batch=1000):
    output=[]
    for i in range(0,len(grid),batch):
        # One previous row preserves breadth delta exactly across chunk boundaries.
        ix=grid[max(0,i-1):i+batch];p={s:f.reindex(ix) for s,f in parts.items()}
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore',message='All-NaN slice encountered',category=RuntimeWarning)
            c=collective(p,universe,95.)
        if c.empty:c=pd.DataFrame(index=ix)
        ret=pd.DataFrame({s:f.return_pct for s,f in p.items()},index=ix);n=ret.notna().sum(axis=1);den=n.replace(0,np.nan);pos=(ret>0).sum(axis=1);neg=(ret<0).sum(axis=1)
        c['directional_valid_symbols']=n;c['directional_coverage_pct']=100*n/len(universe)
        c['directional_breadth']=(100*pos/den).where(c.directional_coverage_pct>=95)
        c['directional_positive']=pos;c['directional_negative']=neg;c['directional_flat']=n-pos-neg
        output.append(c.iloc[1:] if i else c)
    return pd.concat(output) if output else pd.DataFrame(index=grid)

def build(btc_ref,universe,market5,daily,out,start,end):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);market5=Path(market5);daily=Path(daily);uni=sorted(set(universe)|{'BTCUSDT'});errors={};audit={}
    ref=load_bars(btc_ref);ref5=aggregate(ref,'5m').reset_index();refd=aggregate(ref,'1D').reset_index()
    def source(root,s,m):
        p=root/f'{s}.csv.gz';return load_bars(p,m) if p.is_file() else None
    b5=merge_btc(source(market5,'BTCUSDT',5),ref5);bd=merge_btc(source(daily,'BTCUSDT',1440),refd);hour=hourly_context(b5)
    for tf,m in TF.items():
        src=1440 if tf in ('1D','7D') else 5;root=daily if src==1440 else market5;btc=bd if src==1440 else b5
        step=m*MIN;first=boundary(start,tf);first+=step if first<start else 0;grid=pd.Index(np.arange(first,end+1,step),name='close_ms');parts={};audit[tf]={}
        for s in uni:
            try:
                d=btc if s=='BTCUSDT' else source(root,s,src)
                if d is None:raise ValueError('missing source file')
                # Restrict data to sufficient 42-bar warmup and one predecessor for delta.
                d=d.loc[(d.close_ms>first-45*step)&(d.close_ms<=end)]
                b=aggregate(d,tf,src);p=primitives(b,tf);parts[s]=p[['return_pct','relative_volume']]
                audit[tf][s]={'bars':int(len(b)),'valid_flow':int((p.return_pct.notna()&p.relative_volume.notna()).reindex(grid,fill_value=False).sum())}
                if s=='BTCUSDT': bp=b.join(p[['return_pct','relative_volume']]).rename(columns={'close':'btc_price'})
            except (ValueError,KeyError,OSError) as e:errors[f'{tf}:{s}']=str(e)
        if 'BTCUSDT' not in parts:raise RuntimeError('BTC unavailable '+tf)
        # Previous row needed for delta on first exported boundary as well.
        ext=grid.insert(0,first-step);co=collective_batched(parts,uni,ext).reindex(grid)
        a=bp.reindex(grid).join(co);a=a.join(hour.reindex([boundary(int(t),'1h') for t in grid]).set_axis(grid))
        a['global_regime']=a.apply(label,axis=1);a['short_climax_gate']=np.where(a.btc_return_24h.isna(),'UNKNOWN',np.where(a.btc_return_24h<=-3,'ELIGIBLE_RESEARCH','BLOCKED_RESEARCH'))
        tmp=out/f'{tf}.csv.gz.tmp';a.to_csv(tmp,compression='gzip');tmp.replace(out/f'{tf}.csv.gz');print('MI_HISTORY',tf,len(a),'rows',len(parts),'sources',int((a.coverage_pct>=95).sum()),'valid coverage rows',flush=True)
    meta=dict(schema='market_intelligence_v12',universe=uni,universe_mode='fixed current list; survivorship bias unresolved',btc_start_ms=int(start),btc_end_ms=int(end),baseline_candles=42,source_minutes_market=5,daily_source_minutes=1440,errors=errors,coverage=audit,provenance='reconstructed; not LIVE observation; source archive manifests separate',rolling_btc='hourly endpoints, same as V1.1 LIVE')
    (out/'manifest.json').write_text(json.dumps(meta,indent=2));return meta

def main():
    p=argparse.ArgumentParser();p.add_argument('--btc',required=True);p.add_argument('--universe',required=True);p.add_argument('--market-5m',required=True);p.add_argument('--market-1d',required=True);p.add_argument('--start',default='2026-09-01');p.add_argument('--end',default='2026-12-12');p.add_argument('--out',required=True);a=p.parse_args();start=int(pd.Timestamp(a.start,tz='UTC').timestamp()*1000);end=int(pd.Timestamp(a.end,tz='UTC').timestamp()*1000)
    if start>=end:p.error('invalid dates')
    build(a.btc,Path(a.universe).read_text().split(),a.market_5m,a.market_1d,a.out,start,end);print('MI_HISTORY_COMPLETE')
if __name__=='__main__':main()

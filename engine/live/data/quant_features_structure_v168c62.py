"""C.6.2 Structure & Context: level-first contact census, offline and causal.
No divergence gate, no order placement, no strategy fitting. UTC close timestamps.
"""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_opportunity_v168c61 import bars, independent_levels, native_levels, M
from engine.live.data.quant_features_portfolio_v168c5 import sha, write_json
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv

VERSION='UQ_STRUCTURE_CONTEXT_V168C62'
TFS=(3,5,15,30,60,120)
HORIZONS=(5,15,30,60)
CONTACT_COLS=['event_id','symbol','method','level_tf','level_id','origin','known_ms','pivot1_ms','pivot2_ms','low','high','center','close_ms','periodo','approach','contact_number','sequence_start_ms','touch_times','excursion_points','excursion_pct','excursion_ratio','compression','gap_ratio','atr_pre','price','range_ratio_10m','efficiency_30m','volume_rel20','room_pct','room_status','btc_return_5m','btc_return_15m','btc_return_60m','breadth_5m','breadth_15m','breadth_coverage_5m','breadth_coverage_15m']
POST_COLS=['event_id','horizon','status','resolution','resolution_ms','break_net_pct','bounce_net_pct','break_mfe_pct','break_mae_pct','bounce_mfe_pct','bounce_mae_pct']


def rolling_return(c,lag):
    """Contiguous closes, same clock/definition as quant_context_history_v1.returns."""
    c=np.asarray(c,float);out=np.full(len(c),np.nan)
    if len(c)<=lag:return out
    bad=np.r_[0,np.cumsum(~np.isfinite(c)|(c<=0))];ok=(bad[lag+1:]-bad[:-(lag+1)])==0
    i=np.flatnonzero(ok)+lag;out[i]=100*(c[i]/c[i-lag]-1);return out


def pre_arrays(grid):
    g=grid.copy();g[~valid_ohlcv(g)]=np.nan
    p=pd.Series(g[:,3]);hi=pd.Series(g[:,1]);lo=pd.Series(g[:,2]);v=pd.Series(g[:,5]);prev=p.shift(1)
    tr=pd.concat([hi-lo,(hi-prev).abs(),(lo-prev).abs()],axis=1).max(axis=1,skipna=False)
    atr=tr.rolling(14,min_periods=14).mean().shift(1).to_numpy()
    r=(hi.rolling(10).max()-lo.rolling(10).min()).shift(1)
    ratio=(r/r.shift(20).replace(0,np.nan)).to_numpy()
    eff=((p-p.shift(29)).abs()/p.diff().abs().rolling(29).sum().replace(0,np.nan)).shift(1).to_numpy()
    vr=(v/v.rolling(20).mean().shift(1).replace(0,np.nan)).to_numpy()
    return atr,ratio,eff,vr


def compression_type(exc):
    """Three *completed* between-contact excursions, >=15% step contraction/expansion."""
    if len(exc)<3:return 'INSUFFICIENT'
    a,b,c=exc[-3:]
    if min(a,b,c)<=0:return 'INSUFFICIENT'
    if b<=.85*a and c<=.85*b:return 'COMPRESSION'
    if b>=1.15*a and c>=1.15*b:return 'EXPANSION'
    return 'MIXED'


def scan_level(grid,origin,level,pre,start_ms,dev_end,end_ms,good=None):
    """Level fixed before contact candle opens. Separate approach sequences by opposite
    close/gap. Rearm on a close at least 0.25 birth ATR outside the near edge.
    Contact candle's extreme never enters the completed previous excursion.
    """
    atr,ratio,eff,vr=pre;lo,hi,c=(level[k] for k in ('low','high','center'))
    good=valid_ohlcv(grid) if good is None else good;birth=level['atr_birth'];departure=.25*birth if np.isfinite(birth) and birth>0 else .25*(hi-lo)
    first=max(1,(level['known_ms']-origin)//M);last=min(len(grid),(level['last_ms']-origin)//M,(end_ms-origin)//M)
    if first>=last:return []
    # Conservative: invalidate after first missing minute following formation.
    bad=np.flatnonzero(~good[first-1:last]);last=min(last,first-1+int(bad[0])) if len(bad) else last
    side=0;armed=False;touches=[];exc=[];points=[];peak=0.;peak_t=None;peak_p=None;out=[]
    for i in range(first,last):
        t=origin+(i+1)*M;op,h,l,cl=grid[i,:4];p=grid[i-1,3]
        # Previous close determines approach, not pivot origin. Gap across band resets.
        prevside=1 if p>hi else -1 if p<lo else 0
        if (side==1 and p<lo) or (side==-1 and p>hi):side=0;armed=False;touches=[];exc=[];points=[];peak=0.;peak_t=None;peak_p=None
        if side==0 and prevside:
            side=prevside;armed=True;touches=[];exc=[];points=[];peak=0.;peak_t=None;peak_p=None
        if not side:continue
        edge=hi if side==1 else lo
        if (side==1 and op<lo) or (side==-1 and op>hi):side=0;armed=False;touches=[];exc=[];points=[];peak=0.;peak_t=None;peak_p=None;continue
        hit=l<=hi and h>=lo
        if armed and prevside==side and hit:
            if touches:
                exc.append(100*peak/c);points.append([peak_t,peak_p])
            touches.append(t);n=len(touches);gaps=np.diff(touches[-4:])/M
            if start_ms<t<=end_ms:
                out.append(dict(**{k:level[k] for k in ('method','level_tf','level_id','origin','known_ms','pivot1_ms','pivot2_ms','low','high','center')},close_ms=t,periodo='dev' if t<=dev_end else 'check',approach='SUPPORT' if side==1 else 'RESISTANCE',contact_number=n,sequence_start_ms=touches[0],touch_times=json.dumps(touches[-4:]),excursion_points=json.dumps(points[-3:]),excursion_pct=json.dumps(exc[-3:]),excursion_ratio=exc[-1]/exc[-3] if len(exc)>=3 and exc[-3]>0 else np.nan,compression=compression_type(exc),gap_ratio=gaps[-1]/gaps[0] if len(gaps)>=3 and gaps[0]>0 else np.nan,atr_pre=atr[i],price=cl,range_ratio_10m=ratio[i],efficiency_30m=eff[i],volume_rel20=vr[i]))
            armed=False;peak=max(0.,side*(cl-edge));peak_t=t;peak_p=float(cl)
        elif touches:
            candidate=h-edge if side==1 else edge-l
            if candidate>peak:peak=float(candidate);peak_t=t;peak_p=float(h if side==1 else l)
        if (side==1 and cl<lo) or (side==-1 and cl>hi):side=0;armed=False;touches=[];exc=[];points=[];peak=0.;peak_t=None;peak_p=None
        elif not armed and side*(cl-edge)>=departure:armed=True
    return out


def attach_room(events,levels):
    """Nearest other band in breakout direction, same method/TF, as of event close.
    Active levels expire at their recorded end. No synthetic zero/infinite room.
    """
    for row in events:
        t=row['close_ms'];p=row['price'];up=row['approach']=='RESISTANCE'
        # Strict before the current close for the other level; same 1m segment is
        # handled by caller truncating all level lifetimes at first missing minute.
        candidates=[v for v in levels if v['level_id']!=row['level_id'] and v['known_ms']<=t<v['last_ms'] and (v['low']>p if up else v['high']<p)]
        d=[v['low']-p if up else p-v['high'] for v in candidates]
        row['room_pct']=100*min(d)/p if d else np.nan;row['room_status']='OK' if d else 'NO_LEVEL'


def outcome(grid,origin,row,h,period_end,fee=4.,slip=1.):
    """Independent next-open time-only experiments in both directions. A touch
    is known at close_ms, no use of touch candle in POST. Censor period/gaps.
    Resolution: first 0.5 PRE ATR beyond either outer band, tie ambiguous.
    """
    t=row['close_ms'];i=(t-origin)//M;w=grid[i:i+h]
    z=dict(event_id=row['event_id'],horizon=h,status='CENSORED',resolution='UNKNOWN',resolution_ms=np.nan)
    z.update({k:np.nan for k in POST_COLS[5:]})
    if t+h*M>period_end or i<0 or len(w)!=h or not valid_ohlcv(w).all():return z
    up=row['approach']=='RESISTANCE';sign=1 if up else -1;entry=w[0,0];close=w[-1,3];high=w[:,1].max();low=w[:,2].min();cost=(fee+slip)*(1+close/entry)/100
    z.update(status='OK',break_net_pct=sign*100*(close/entry-1)-cost,bounce_net_pct=-sign*100*(close/entry-1)-cost,break_mfe_pct=max(0.,100*((high/entry-1) if up else (1-low/entry))),break_mae_pct=max(0.,100*((1-low/entry) if up else (high/entry-1))))
    z['bounce_mfe_pct']=z['break_mae_pct'];z['bounce_mae_pct']=z['break_mfe_pct']
    atr=row['atr_pre']
    if not np.isfinite(atr) or atr<=0:return z
    z['resolution']='UNRESOLVED'
    for j,b in enumerate(w):
        upper=b[1]>=row['high']+.5*atr;lower=b[2]<=row['low']-.5*atr
        if upper or lower:
            z['resolution']='AMBIGUOUS' if upper and lower else 'BREAK' if upper==up else 'DEFENSE';z['resolution_ms']=t+(j+1)*M;break
    return z


def summarize(pre,post):
    d=pre.merge(post,on='event_id',validate='one_to_many');cols=['periodo','method','level_tf','approach','compression','horizon'];rows=[];daily=[]
    for keys,g in d.groupby(cols,sort=True):
        q=g[g.status.eq('OK')];r=q[q.resolution.ne('UNKNOWN')];b=r.resolution.eq('BREAK');times=q.groupby('close_ms').break_net_pct.mean();days=q.assign(day=q.close_ms//86400000).groupby('day').break_net_pct.mean()
        rows.append(dict(zip(cols,keys),n=len(g),evaluable=len(q),assets=q.symbol.nunique(),levels=q[['symbol','level_id']].drop_duplicates().shape[0],instants=len(times),days=len(days),breaks=int(b.sum()),defenses=int(r.resolution.eq('DEFENSE').sum()),ambiguous=int(r.resolution.eq('AMBIGUOUS').sum()),unresolved=int(r.resolution.eq('UNRESOLVED').sum()),break_pct=100*b.mean() if len(r) else np.nan,break_net_mean=q.break_net_pct.mean(),bounce_net_mean=q.bounce_net_pct.mean(),break_net_by_instant=times.mean(),bounce_net_by_instant=q.groupby('close_ms').bounce_net_pct.mean().mean(),break_net_by_day=days.mean(),break_positive_days=int(days.gt(0).sum())))
        for day,k in q.groupby(q.close_ms//86400000):daily.append(dict(zip(cols,keys),day=int(day),n=len(k),break_net_mean=k.break_net_pct.mean(),bounce_net_mean=k.bounce_net_pct.mean(),instants=k.close_ms.nunique()))
    return pd.DataFrame(rows,columns=cols+['n','evaluable','assets','levels','instants','days','breaks','defenses','ambiguous','unresolved','break_pct','break_net_mean','bounce_net_mean','break_net_by_instant','bounce_net_by_instant','break_net_by_day','break_positive_days']),pd.DataFrame(daily,columns=cols+['day','n','break_net_mean','bounce_net_mean','instants'])


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--symbols',default='BTCUSDT,ETHUSDT,IRYSUSDT,TAOUSDT');p.add_argument('--tfs',default='5,15,30,60,120');p.add_argument('--breadth',action='store_true');p.add_argument('--fee',type=float,default=4.);p.add_argument('--slip',type=float,default=1.);a=p.parse_args(argv)
    root=Path(a.run).resolve();out=Path(a.out).resolve();m=json.loads((root/'summary.json').read_text())
    if m['version']!='UQ_CONFLUENCE_V16' or m['phase']!='COMPLETE' or (root/'RUNNING').exists() or sha(root/'plan.json')!=m['plan_sha256']:raise ValueError('Invalid source')
    par=next(v for v in m['parents'] if v['name']=='nov30_full_recovered_v11');pp=Path(par['path'])/'summary.json'
    if sha(pp)!=par['summary_sha256']:raise ValueError('Parent hash mismatch')
    parent=json.loads(pp.read_text());dataset=Path(parent['dataset']);dp=json.loads((dataset/'plan.json').read_text());origin=dp['origin_ms'];universe=sorted(set(m['symbols'])&set(parent['source_hashes']));syms=universe if a.symbols.upper()=='ALL' else list(dict.fromkeys(x.strip().upper() for x in a.symbols.split(',') if x.strip()));tfs=sorted(set(map(int,a.tfs.split(','))))
    if not syms or not set(syms)<=set(universe) or not set(tfs)<=set(TFS) or not tfs or not np.isfinite([a.fee,a.slip]).all() or min(a.fee,a.slip)<0:raise ValueError('Invalid parameters or symbol outside frozen universe')
    start=max(m['start_ms'],parent['calibration_end_ms']);dev_end=min(m['end_ms'],parent['development_end_ms']);end=min(m['end_ms'],parent['end_ms']);bounds={'dev':dev_end,'check':end}
    def loader(s):
        g,meta=load_symbol(dataset,dp,s)
        if meta['sha256']!=parent['source_hashes'][s]:raise ValueError('History hash mismatch '+s)
        return g
    out.mkdir();(out/'RUNNING').touch();ctx={};used=set(syms)
    if 'BTCUSDT' in universe:
        btc=loader('BTCUSDT');btc[~valid_ohlcv(btc)]=np.nan;used.add('BTCUSDT')
        for h in (5,15,60):ctx[f'btc_return_{h}m']=rolling_return(btc[:,3],h)
    breadth={}
    if a.breadth:
        counts={}
        for k,s in enumerate(universe):
            g=loader(s)
            for tf in (5,15):
                b,e=bars(g,origin,tf);r=rolling_return(b[:,3],1);ok=np.isfinite(r)
                if tf not in counts:counts[tf]=(e,np.zeros(len(r),int),np.zeros(len(r),int))
                _,num,den=counts[tf];num+=r>0;den+=ok
            if (k+1)%50==0:print('C62 BREADTH',k+1,'/',len(universe),flush=True)
        for tf,(e,num,den) in counts.items():
            cv=den/len(universe);v=np.divide(100.*num,den,out=np.full(len(den),np.nan),where=(den>0)&(cv>=.8));breadth[tf]=(e,v,100*cv)
        used.update(universe)
    all_pre=[];all_post=[];catalog=[];coverage=[]
    for s in syms:
        grid=loader(s);pre=pre_arrays(grid);good=valid_ohlcv(grid);next_bad=np.minimum.accumulate(np.where(~good,np.arange(len(grid)),len(grid))[::-1])[::-1]
        for tf in tfs:
            b,e=bars(grid,origin,tf);use=e<=end;b,e=b[use],e[use];tables=[('INDEPENDENT',independent_levels(b,e,tf))]
            if tf==30:tables.append(('HLL_NATIVE',native_levels(s,b,e)))
            for method,levels in tables:
                events=[]
                for lv in levels:
                    i=(lv['known_ms']-origin)//M
                    if 0<=i<len(grid):lv['last_ms']=min(lv['last_ms'],origin+int(next_bad[i])*M)
                    catalog.append(dict(symbol=s,**lv));events.extend(scan_level(grid,origin,lv,pre,start,dev_end,end,good))
                attach_room(events,levels)
                for row in events:
                    row['symbol']=s;row['event_id']=f'{s}|{method}|{row["level_id"]}|{row["close_ms"]}';i=(row['close_ms']-origin)//M-1
                    for h in (5,15,60):row[f'btc_return_{h}m']=ctx[f'btc_return_{h}m'][i] if f'btc_return_{h}m' in ctx else np.nan
                    for bt in (5,15):
                        j=-1
                        if bt in breadth:e,v,cv=breadth[bt];j=int(np.searchsorted(e,row['close_ms'],side='right')-1)
                        row[f'breadth_{bt}m']=v[j] if j>=0 else np.nan;row[f'breadth_coverage_{bt}m']=cv[j] if j>=0 else np.nan
                    all_post.extend(outcome(grid,origin,row,h,bounds[row['periodo']],a.fee,a.slip) for h in HORIZONS)
                all_pre.extend(events);coverage.append(dict(symbol=s,method=method,level_tf=tf,levels=len(levels),contacts=len(events),compressions=sum(v['compression']=='COMPRESSION' for v in events),valid_1m=int(good.sum()),total_1m=len(good)))
        print('C62 STRUCTURE',s,'contacts',sum(v['contacts'] for v in coverage if v['symbol']==s),flush=True)
    f=pd.DataFrame(all_pre,columns=CONTACT_COLS);z=pd.DataFrame(all_post,columns=POST_COLS)
    if f.event_id.duplicated().any():raise ValueError('Duplicate contact identity')
    f.to_csv(out/'contacts.csv.gz',index=False,compression='gzip');z.to_csv(out/'outcomes.csv.gz',index=False,compression='gzip');pd.DataFrame(catalog,columns=['symbol','method','level_tf','level_id','origin','known_ms','pivot1_ms','pivot2_ms','low','high','center','atr_birth','segment','last_ms']).to_csv(out/'atlas.csv.gz',index=False,compression='gzip');pd.DataFrame(coverage).to_csv(out/'coverage.csv',index=False);stats,daily=summarize(f,z);stats.to_csv(out/'stats.csv',index=False);daily.to_csv(out/'daily.csv',index=False)
    write_json(out/'summary.json',dict(version=VERSION,phase='COMPLETE',source_sha256=sha(root/'summary.json'),dataset=str(dataset),dataset_plan_sha256=sha(dataset/'plan.json'),source_hashes={s:parent['source_hashes'][s] for s in used},symbols=syms,tfs=tfs,periods=dict(start=start,dev_end=dev_end,end=end),horizons=list(HORIZONS),fee=a.fee,slip=a.slip,breadth=a.breadth,breadth_universe=universe if a.breadth else [],contacts=len(f),compressions=int(f.compression.eq('COMPRESSION').sum()),mode='EXPLORATORY_NOVEMBER_STRUCTURE_FIRST',protocol=dict(rearm_atr_birth=.25,min_contacts=4,contraction_step=.15,reaction_atr=.5,entry='next_open',exit='time_close',cost='bps of entry and exit notional, as V163',native_end='native lifecycle',independent_ttl=160),file_hashes={v.name:sha(v) for v in out.iterdir() if v.is_file() and v.name!='RUNNING'},code_hashes={Path(__file__).name:sha(Path(__file__)), 'quant_features_opportunity_v168c61.py':sha(Path(__file__).with_name('quant_features_opportunity_v168c61.py')), 'horizontal_level_lifecycle_v21.py':sha(Path(__file__).resolve().parents[3]/'horizontal_level_lifecycle_v21.py')}))
    (out/'RUNNING').unlink();print('UQ168C62_COMPLETE',flush=True)

if __name__=='__main__':main()

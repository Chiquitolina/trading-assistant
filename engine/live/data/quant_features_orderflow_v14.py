"""Offline executed flow. UTC exclusive closes. No L2 or fill assumptions."""
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import aggregate, valid_ohlcv
from engine.live.data.quant_features_footprint_v13 import chunks,paths,verify,daystr,DAY
from engine.live.data.quant_features_geometry_v12 import enrich
from engine.live.data.quant_features_volume_v13 import KEYS,ratio

VERSION='UQ_ORDERFLOW_V14'
STEP=60000
LEVELS=12
TOL=.01
# One candle profile: uniform price bins, not tick-level or resting depth.
COLUMNS=('close_ms','valid','buy_quote','sell_quote','delta_quote','delta_pct','delta_high','delta_low','agg_records','poc_price','poc_rel','val_low','val_high','buy_imbalance_bins','sell_imbalance_bins','buy_stack','sell_stack','upper_delta_pct','lower_delta_pct')
ANCHOR_METRICS=('delta_pct','poc_rel','buy_imbalance_bins','sell_imbalance_bins','buy_stack','sell_stack','upper_delta_pct','lower_delta_pct')
FIELDS=tuple([f'{a}_{k}' for a in ('base','h1','valley','h2') for k in ANCHOR_METRICS]+[f'{a}_{k}' for a in ('i1','pb','i2') for k in ('buy_quote','sell_quote','delta_quote','delta_pct','agg_records','aligned_delta_pct','price_efficiency')]+['h2_vs_h1_aligned_delta_change','i2_vs_i1_aligned_delta_change','i2_vs_i1_quote_mean','cvd_h2_minus_h1','cvd_extreme_confirm','mechanism_exhaustion','mechanism_capitulation','mechanism_pressure','mechanism_absorption_proxy'])
STATUS='flow_status'

def _stack(mask):
    best=run=0
    for v in mask:
        run=run+1 if v else 0;best=max(best,run)
    return best

def profile(buy,sell,low,high):
    """70% contiguous value area: expand from POC, choose larger adjacent bin;
    ties choose lower price. Imbalance same bin >=3x other side, nonzero both,
    minimum 1% candle total per dominant side. Not diagonal/tick imbalances.
    """
    v=buy+sell;total=float(v.sum());n=len(v)
    if total<=0:return [np.nan]*10
    w=(high-low)/n;p=int(np.argmax(v));l=r=p;mass=v[p]
    while mass<.7*total and (l>0 or r<n-1):
        if l>0 and (r==n-1 or v[l-1]>=v[r+1]):l-=1;mass+=v[l]
        else:r+=1;mass+=v[r]
    bm=(sell>0)&(buy>=3*sell)&(buy>=.01*total);sm=(buy>0)&(sell>=3*buy)&(sell>=.01*total)
    q=max(1,n//4)
    return [low+(p+.5)*w,(p+.5)/n if w>0 else .5,low+l*w,low+(r+1)*w,int(bm.sum()),int(sm.sum()),_stack(bm),_stack(sm),100*ratio((buy[-q:]-sell[-q:]).sum(),v[-q:].sum()),100*ratio((buy[:q]-sell[:q]).sum(),v[:q].sum())]

def reconstruct(grid,origin,tfs,root,symbol,archives,start,end):
    """Read each frozen checked daily ZIP once per symbol. Reconcile base/quote
    and price range at 1m. Compose delta high/low from sequential 1m increments.
    Higher TF accepted only when EVERY constituent 1m is reconciled.
    `archives` maps UTC day to expected sha, None for missing; no network.
    """
    if origin%STEP or start%DAY or end%DAY or start>=end:raise ValueError('Unaligned dates')
    n=len(grid);close=origin+(np.arange(n)+1)*STEP
    buy=np.zeros(n);sell=np.zeros(n);qty=np.zeros(n);count=np.zeros(n,np.int64);dh=np.zeros(n);dl=np.zeros(n);bad=np.zeros(n,bool);present=np.zeros(n,bool)
    # Track first/last/observed range for OHLC check, independent of volume.
    op=np.full(n,np.nan);cl=op.copy();hi=np.full(n,-np.inf);lo=np.full(n,np.inf)
    arrays={}
    for tf in sorted(set(tfs)):
        b,t=aggregate(grid,origin,tf);offset=int(t[0]-tf*STEP) if len(t) else origin
        arrays[tf]=(b,t,offset,np.zeros((len(t),LEVELS)),np.zeros((len(t),LEVELS)))
    last_global=None;last_time=None
    for d in range(start,end,DAY):
        day=daystr(d);expected=archives.get(day)
        if expected is None:continue
        p,c=paths(root,symbol,day)
        if verify(p,c)!=expected:raise ValueError('Frozen archive changed: '+str(p))
        daymask=(close>d)&(close<=d+DAY);present|=daymask
        for x in chunks(p):
            if x.empty:continue
            ids=x.id.to_numpy();ms=x.ms.to_numpy();price=x.price.to_numpy();q=x.qty.to_numpy();maker=x.maker.str.lower();quote=price*q
            if (np.diff(ids)<=0).any() or (np.diff(ms)<0).any() or (last_global is not None and ids[0]<=last_global) or (last_time is not None and ms[0]<last_time) or not maker.isin(['true','false']).all() or not np.isfinite(quote).all() or (price<=0).any() or (q<=0).any() or (ms<d).any() or (ms>=d+DAY).any() or (x['first']>x['last']).any():raise ValueError('Invalid trade sequence '+p.name)
            last_global=int(ids[-1]);last_time=int(ms[-1]);m=(ms>=origin)&(ms<origin+n*STEP)
            ms=ms[m];pr=price[m];qt=q[m];quote=quote[m];mk=maker.to_numpy()[m]=='true'
            if not len(ms):continue
            ix=((ms-origin)//STEP).astype(int);sg=np.where(mk,-quote,quote)
            starts=np.r_[0,np.flatnonzero(np.diff(ix))+1];ends=np.r_[starts[1:]-1,len(ix)-1];u=ix[starts]
            # Compute within-minute path BEFORE updating totals; works across chunks.
            cs=np.cumsum(sg);prior=np.r_[0.,cs[starts[1:]-1]];path=cs-np.repeat(prior,ends-starts+1)+np.repeat(buy[u]-sell[u],ends-starts+1)
            np.maximum.at(dh,ix,path);np.minimum.at(dl,ix,path)
            op[u]=np.where(count[u]==0,pr[starts],op[u]);cl[u]=pr[ends];np.maximum.at(hi,ix,pr);np.minimum.at(lo,ix,pr)
            np.add.at(buy,ix[~mk],quote[~mk]);np.add.at(sell,ix[mk],quote[mk]);np.add.at(qty,ix,qt);np.add.at(count,ix,1)
            bad[u]|=~np.isfinite(grid[u,:6]).all(axis=1)
            for tf,(b,t,offset,pb,ps) in arrays.items():
                k=((ms-offset)//(tf*STEP)).astype(int);ok=(k>=0)&(k<len(t));k=k[ok];pr2=pr[ok];q2=quote[ok];mk2=mk[ok]
                low=b[k,2];high=b[k,1];ok=np.isfinite(low)&np.isfinite(high)&(high>=low);k=k[ok];pr2=pr2[ok];q2=q2[ok];mk2=mk2[ok];low=low[ok];high=high[ok]
                z=np.floor(np.divide((pr2-low)*LEVELS,high-low,out=np.zeros(len(k)),where=high>low)).astype(int).clip(0,LEVELS-1)
                np.add.at(pb,(k[~mk2],z[~mk2]),q2[~mk2]);np.add.at(ps,(k[mk2],z[mk2]),q2[mk2])
    observed=buy+sell;valid=present&(~bad)&valid_ohlcv(grid)&(count>0)&(grid[:,4]>0)&(grid[:,5]>0)&(abs(observed-grid[:,5])<=TOL*grid[:,5])&(abs(qty-grid[:,4])<=TOL*grid[:,4])
    for obs,k in [(op,0),(hi,1),(lo,2),(cl,3)]:valid &= np.isclose(obs,grid[:,k],rtol=1e-8,atol=1e-12)
    result={}
    for tf,(b,t,offset,pb,ps) in arrays.items():
        # Retain only requested range. No synthetic zero for missing periods.
        selected=np.flatnonzero((t>start)&(t<=end)&(t-tf*STEP>=start));f=np.full((len(selected),len(COLUMNS)),np.nan)
        f[:,0]=t[selected];f[:,1]=0
        for j,k in enumerate(selected):
            a=int((t[k]-tf*STEP-origin)//STEP);z=a+tf
            if a<0 or z>n or not valid[a:z].all():continue
            bv=buy[a:z];sv=sell[a:z];dv=bv-sv;prev=np.r_[0.,np.cumsum(dv[:-1])];B=float(bv.sum());S=float(sv.sum())
            if not np.isclose(pb[k].sum(),B,rtol=1e-9,atol=1e-6) or not np.isclose(ps[k].sum(),S,rtol=1e-9,atol=1e-6):raise ValueError('Profile conservation failed')
            f[j,1:9]=[1,B,S,B-S,100*ratio(B-S,B+S),max(0.,float((prev+dh[a:z]).max())),min(0.,float((prev+dl[a:z]).min())),count[a:z].sum()]
            f[j,9:]=profile(pb[k],ps[k],b[k,2],b[k,1])
        result[tf]=pd.DataFrame(f,columns=COLUMNS).astype({'close_ms':'int64','valid':'bool'})
    return result

def cvd_ohlc(flow):
    """Reset to zero at the first covered candle and after each missing candle.
    Never join CVD levels across gaps. High/low include opening delta=0."""
    out=np.full((len(flow),4),np.nan);acc=0.
    for i,r in enumerate(flow.itertuples(index=False)):
        if not r.valid:acc=0.;continue
        out[i]=[acc,acc+r.delta_high,acc+r.delta_low,acc+r.delta_quote];acc+=r.delta_quote
    return pd.DataFrame(out,columns=['open','high','low','close'],index=flow.index)

def pair_flow(flow,row):
    f={k:np.nan for k in FIELDS};f[STATUS]='OUTSIDE_WINDOW'
    ts=np.array([int(row[k]) for k in ('base_ms','anchor_ms','valley_ms','h2_ms')]);t=flow.close_ms.to_numpy();ix=np.searchsorted(t,ts)
    if len(t)==0 or (ix>=len(t)).any() or not np.array_equal(t[ix],ts):return f
    a,j,v,k=ix
    if not a<j<v<k or ts[-1]>int(row['close_ms']) or np.any(np.diff(t[a:k+1])!=int(row['tf'])*STEP):f[STATUS]='INVALID_ANCHOR';return f
    if row['direction'] not in ('SHORT','LONG'):f[STATUS]='INVALID_ANCHOR';return f
    sign=1 if row['direction']=='SHORT' else -1
    for label,i in zip(('base','h1','valley','h2'),ix):
        if flow.valid.iloc[i]:
            for key in ANCHOR_METRICS:f[f'{label}_{key}']=float(flow[key].iloc[i])
    g=flow.iloc[a:k+1]
    if not g.valid.all():f[STATUS]='MISSING_OR_UNRECONCILED';return f
    f[STATUS]='OK';means=[]
    for label,l,r,direction,dist in [('i1',a,j,sign,row['first_impulse_atr']),('pb',j+1,v,-sign,row['pullback_atr']),('i2',v+1,k,sign,row['second_impulse_atr'])]:
        x=flow.iloc[l:r+1];B=x.buy_quote.sum();S=x.sell_quote.sum();delta=B-S;dp=100*ratio(delta,B+S);means.append((B+S)/len(x))
        # displacement ATR per 10 percentage points of ABS signed delta share.
        # NaN for <1% share, not division by near-zero.
        f.update({f'{label}_{name}':float(value) for name,value in dict(buy_quote=B,sell_quote=S,delta_quote=delta,delta_pct=dp,agg_records=x.agg_records.sum(),aligned_delta_pct=direction*dp,price_efficiency=ratio(float(dist)*10,abs(dp)) if abs(dp)>=1 else np.nan).items()})
    f['h2_vs_h1_aligned_delta_change']=sign*(f['h2_delta_pct']-f['h1_delta_pct'])
    f['i2_vs_i1_aligned_delta_change']=f['i2_aligned_delta_pct']-f['i1_aligned_delta_pct'];f['i2_vs_i1_quote_mean']=ratio(means[2],means[0])
    f['cvd_h2_minus_h1']=float(flow.delta_quote.iloc[j+1:k+1].sum());f['cvd_extreme_confirm']=float(sign*f['cvd_h2_minus_h1']>0)
    # Nonexclusive PRE proxies; no assertion of true absorption/capitulation.
    f['mechanism_exhaustion']=float(f['i1_aligned_delta_pct']>=5 and f['i2_vs_i1_aligned_delta_change']<=-10 and row['speed_ratio']<=.8) if np.isfinite(row['speed_ratio']) else np.nan
    f['mechanism_capitulation']=float(f['i2_vs_i1_quote_mean']>=2 and f['i2_aligned_delta_pct']>=10)
    f['mechanism_pressure']=float(f['pb_aligned_delta_pct']>=10 and row['pullback_impulse_pct']>=20) if np.isfinite(row['pullback_impulse_pct']) else np.nan
    f['mechanism_absorption_proxy']=float(f['i2_aligned_delta_pct']>=15 and row['height_atr']<=.5) if np.isfinite(row['height_atr']) else np.nan
    return f

def build_features(events,flows):
    e=enrich(events[events.stage.eq('FORMATION')]);out=[]
    if e.duplicated(KEYS).any():raise ValueError('Duplicate formation')
    for tf,g in e.groupby('tf'):
        for row in g.to_dict('records'):out.append({**{k:row[k] for k in KEYS},**pair_flow(flows[int(tf)],row)})
    return pd.DataFrame(out,columns=KEYS+[STATUS]+list(FIELDS))

BINS={'h1_delta_pct':[-101,-20,-5,5,20,101],'valley_delta_pct':[-101,-20,-5,5,20,101],'h2_delta_pct':[-101,-20,-5,5,20,101],'pb_aligned_delta_pct':[-101,-20,-5,5,20,101],'i2_vs_i1_aligned_delta_change':[-201,-20,-10,0,10,20,201],'i2_vs_i1_quote_mean':[0,.5,.8,1,2,5,np.inf],'h2_poc_rel':[0,.25,.5,.75,1.00001]}

def groups(g):
    yield 'coverage','ALL',g
    for name,x in g.groupby(STATUS):yield 'coverage',name,x
    g=g[g[STATUS].eq('OK')]
    for metric,edges in BINS.items():
        lab=pd.cut(g[metric],edges,right=False,labels=[f'{a:g}:{b:g}' for a,b in zip(edges,edges[1:])]).astype(object).fillna('UNKNOWN')
        for name,x in g.groupby(lab):yield metric,name,x
    for metric in ('cvd_extreme_confirm','mechanism_exhaustion','mechanism_capitulation','mechanism_pressure','mechanism_absorption_proxy'):
        for name,x in g.groupby(g[metric].map({0.:'NO',1.:'YES'}).fillna('UNKNOWN')):yield metric,name,x
    # Fixed factorial: counter-directional valley delta × geometric pullback.
    delta=np.where(g.direction.eq('SHORT'),-g.valley_delta_pct,g.valley_delta_pct)
    d=np.where(delta>=10,'COUNTER',np.where(delta<=-10,'ALIGNED','NEUTRAL'))
    p=np.where(g.pullback_impulse_pct<20,'SHALLOW',np.where(g.pullback_impulse_pct<50,'MID','DEEP'))
    lab=pd.Series([a+'_'+b for a,b in zip(d,p)],index=g.index).where(np.isfinite(g.pullback_impulse_pct)&np.isfinite(g.valley_delta_pct),'UNKNOWN')
    for name,x in g.groupby(lab):yield 'valley_delta_x_depth',name,x

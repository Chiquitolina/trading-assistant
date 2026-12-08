"""V1.5 diagnostic reconstruction; V1.4 reconciliation rules unchanged."""
import numpy as np
import pandas as pd
from engine.live.data.quant_features_orderflow_v14 import (STEP, LEVELS, TOL, COLUMNS, profile, ratio, aggregate, valid_ohlcv, chunks, paths, verify, daystr, DAY)
DIAGNOSTIC_COLUMNS=['close_ms','reason','expected_quote','observed_quote','expected_base','observed_base','records','expected_open','observed_open','expected_high','observed_high','expected_low','observed_low','expected_close','observed_close']

def reconstruct_diagnostic(grid,origin,tfs,root,symbol,archives,start,end):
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
    tests = {'MISSING_ARCHIVE':~present, 'INVALID_OHLCV':~valid_ohlcv(grid)|bad,
             'NO_TRADES':count==0, 'ZERO_REFERENCE_VOLUME':(grid[:,4]<=0)|(grid[:,5]<=0),
             'QUOTE_MISMATCH':~(abs(observed-grid[:,5])<=TOL*grid[:,5]),
             'BASE_MISMATCH':~(abs(qty-grid[:,4])<=TOL*grid[:,4])}
    for obs,k,name in [(op,0,'OPEN'),(hi,1,'HIGH'),(lo,2,'LOW'),(cl,3,'CLOSE')]:
        tests[name+'_MISMATCH']=~np.isclose(obs,grid[:,k],rtol=1e-8,atol=1e-12)
    selected_min=(close>start)&(close<=end)
    invalid=np.flatnonzero(selected_min&~valid)
    diagnostics=[]
    for i in invalid:
        reasons=['MISSING_ARCHIVE'] if not present[i] else [k for k,x in tests.items() if x[i]]
        diagnostics.append(dict(close_ms=int(close[i]),reason='|'.join(reasons),expected_quote=grid[i,5],observed_quote=observed[i],expected_base=grid[i,4],observed_base=qty[i],records=int(count[i]),expected_open=grid[i,0],observed_open=op[i],expected_high=grid[i,1],observed_high=hi[i] if count[i] else np.nan,expected_low=grid[i,2],observed_low=lo[i] if count[i] else np.nan,expected_close=grid[i,3],observed_close=cl[i]))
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
    return result,pd.DataFrame(diagnostics,columns=DIAGNOSTIC_COLUMNS)

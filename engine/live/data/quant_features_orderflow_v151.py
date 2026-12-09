"""V1.5.1 dual reconciliation, without rewriting timestamps or trades."""
import numpy as np
import pandas as pd
from engine.live.data.quant_features_orderflow_v14 import (STEP, LEVELS, TOL, COLUMNS, profile, ratio, aggregate, valid_ohlcv, chunks, paths, verify, daystr, DAY)
DIAGNOSTIC_COLUMNS=['close_ms','reason','expected_quote','observed_quote','expected_base','observed_base','records','expected_open','observed_open','expected_high','observed_high','expected_low','observed_low','expected_close','observed_close']

def reconstruct_compare(grid,origin,tfs,root,symbol,archives,start,end):
    """One streaming pass; retain V1.5 strict and independently checked TF.
    UTC [open,close). OHLCV reference is aggregated from immutable 1m source.
    Tolerance unchanged (1% base/quote, 1e-8 relative prices).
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
    # An empty minute is only accepted with verified archive, zero reference
    # base/quote, a flat reference price and an identical preceding close.
    refok=valid_ohlcv(grid)
    flat=np.all(np.isclose(grid[:,:4],grid[:,3,None],rtol=1e-8,atol=1e-12),axis=1)
    carried=np.zeros(n,bool)
    if n>1:carried[1:]=refok[:-1]&np.isclose(grid[1:,0],grid[:-1,3],rtol=1e-8,atol=1e-12)
    no_trade=present&refok&flat&carried&(count==0)&(grid[:,4]==0)&(grid[:,5]==0)
    # Flag candidate boundary compensation; NEVER move a trade or repair 1m.
    qb=observed-grid[:,5];bb=qty-grid[:,4];boundary=np.zeros(n,bool)
    if n>1:
        match=(present[:-1]&present[1:]&refok[:-1]&refok[1:]&(~valid[:-1])&(~valid[1:])
               &(qb[:-1]*qb[1:]<0)&(bb[:-1]*bb[1:]<0)
               &np.isclose(qb[:-1]+qb[1:],0.,rtol=0,atol=1e-6)
               &np.isclose(bb[:-1]+bb[1:],0.,rtol=0,atol=1e-8))
        boundary[:-1]|=match;boundary[1:]|=match
    for r in diagnostics:
        i=int((r['close_ms']-origin)//STEP)-1
        r['minute_quality']='VERIFIED_NO_TRADES' if no_trade[i] else 'BOUNDARY_MISMATCH_CANDIDATE' if boundary[i] else 'REJECTED'
        r['boundary_candidate']=bool(boundary[i])
    diag=pd.DataFrame(diagnostics,columns=DIAGNOSTIC_COLUMNS+['minute_quality','boundary_candidate'])
    strict={};direct={};audits={}
    for tf,(b,t,offset,pb,ps) in arrays.items():
        selected=np.flatnonzero((t>start)&(t<=end)&(t-tf*STEP>=start));f=np.full((len(selected),len(COLUMNS)),np.nan)
        f[:,0]=t[selected];f[:,1]=0;old=f.copy();rows=[]
        for j,k in enumerate(selected):
            a=int((t[k]-tf*STEP-origin)//STEP);z=a+tf
            if a<0 or z>n:raise ValueError('Invalid aggregate alignment')
            bv=buy[a:z];sv=sell[a:z];dv=bv-sv;prev=np.r_[0.,np.cumsum(dv[:-1])];B=float(bv.sum());S=float(sv.sum());Q=float(qty[a:z].sum());records=int(count[a:z].sum())
            expected=b[k];legacy=bool(valid[a:z].all());reasons=[]
            complete=bool(present[a:z].all())
            if not complete:reasons.append('MISSING_ARCHIVE')
            if not refok[a:z].all():reasons.append('INVALID_OHLCV')
            if np.any((count[a:z]==0)&(grid[a:z,4]==0)&(grid[a:z,5]==0)&~no_trade[a:z]):reasons.append('UNVERIFIED_EMPTY_MINUTE')
            # Reference uses last-price carry for legitimate no-trade minutes.
            # Include those reference prices for OHLC only, never for flow.
            traded=count[a:z]>0;empty=no_trade[a:z];observed_ohlc=np.full(4,np.nan)
            known=traded|empty
            if known.any():
                ix=np.flatnonzero(known);first=a+ix[0];last=a+ix[-1]
                observed_ohlc[0]=op[first] if count[first] else grid[first,0]
                observed_ohlc[3]=cl[last] if count[last] else grid[last,3]
                observed_ohlc[1]=max(float(hi[a:z].max()),float(grid[a:z,1][empty].max()) if empty.any() else -np.inf)
                observed_ohlc[2]=min(float(lo[a:z].min()),float(grid[a:z,2][empty].min()) if empty.any() else np.inf)
            if not np.isfinite(expected[:6]).all():reasons.append('INVALID_TF_REFERENCE')
            else:
                for v,ref,label in [(B+S,expected[5],'QUOTE'),(Q,expected[4],'BASE')]:
                    if not abs(v-ref)<=TOL*ref:reasons.append(label+'_MISMATCH')
                for v,ref,label in zip(observed_ohlc,expected[:4],['OPEN','HIGH','LOW','CLOSE']):
                    if not np.isclose(v,ref,rtol=1e-8,atol=1e-12):reasons.append(label+'_MISMATCH')
            if records==0 and not empty.all():reasons.append('NO_TRADES_UNVERIFIED')
            # 1m remains strict except verified zero-volume carry. No boundary repair.
            ok=not reasons and (tf>1 or legacy or bool(empty.all()))
            if not ok and not reasons:reasons.append('MINUTE_STRICT_REJECTED')
            quality=('VERIFIED_STRICT' if legacy else 'VERIFIED_NO_TRADES' if records==0 else 'VERIFIED_TF_DIRECT') if ok else 'MISSING_DATA' if not complete else 'REJECTED'
            if legacy or ok:
                if not np.isclose(pb[k].sum(),B,rtol=1e-9,atol=1e-6) or not np.isclose(ps[k].sum(),S,rtol=1e-9,atol=1e-6):raise ValueError('Profile conservation failed')
                values=[1,B,S,B-S,100*ratio(B-S,B+S),max(0.,float((prev+dh[a:z]).max())),min(0.,float((prev+dl[a:z]).min())),records,*profile(pb[k],ps[k],b[k,2],b[k,1])]
                if legacy:old[j,1:]=values
                if ok:f[j,1:]=values
            rows.append(dict(close_ms=int(t[k]),tf=tf,quality=quality,strict_valid=legacy,direct_valid=ok,reason='|'.join(reasons),archive_complete=complete,strict_rejected_minutes=int((~valid[a:z]).sum()),verified_empty_minutes=int(empty.sum()),boundary_candidate_minutes=int(boundary[a:z].sum()),expected_quote=expected[5],observed_quote=B+S,expected_base=expected[4],observed_base=Q,records=records,expected_open=expected[0],observed_open=observed_ohlc[0],expected_high=expected[1],observed_high=observed_ohlc[1],expected_low=expected[2],observed_low=observed_ohlc[2],expected_close=expected[3],observed_close=observed_ohlc[3]))
        strict[tf]=pd.DataFrame(old,columns=COLUMNS).astype({'close_ms':'int64','valid':'bool'})
        direct[tf]=pd.DataFrame(f,columns=COLUMNS).astype({'close_ms':'int64','valid':'bool'})
        audits[tf]=pd.DataFrame(rows,columns=['close_ms','tf','quality','strict_valid','direct_valid','reason','archive_complete','strict_rejected_minutes','verified_empty_minutes','boundary_candidate_minutes','expected_quote','observed_quote','expected_base','observed_base','records','expected_open','observed_open','expected_high','observed_high','expected_low','observed_low','expected_close','observed_close'])
    return strict,direct,diag,audits


def load_window(dataset,symbol,expected,root,tf,first,last):
    """Same source contract and closed-window cut as V1.5; no disk outputs."""
    import json
    from pathlib import Path
    from engine.live.data.quant_features_orderflow_v15 import requested_days
    from engine.live.data.quant_features_orderflow_audit_v14 import archive_snapshot
    from engine.live.data.rsi_market_history_v351 import load_symbol
    ds=Path(dataset);plan=json.loads((ds/'plan.json').read_text());grid,meta=load_symbol(ds,plan,symbol)
    if meta['sha256']!=expected:raise ValueError('Dataset differs from parent')
    origin=int(plan['origin_ms']);start=(int(first)-tf*STEP)//DAY*DAY;end=((int(last)-1)//DAY+1)*DAY
    arc=archive_snapshot(Path(root),[symbol],requested_days(first,last,tf))[symbol]
    grid=grid[:max(0,(int(last)-origin)//STEP)]
    strict,direct,diag,audits=reconstruct_compare(grid,origin,[tf],root,symbol,arc,start,end)
    return strict[tf],direct[tf],diag,audits[tf],arc

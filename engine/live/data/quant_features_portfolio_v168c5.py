"""Offline portfolio grid. Frozen PRE cohorts; common complete horizon; DEV only selection."""
import argparse
import hashlib
import itertools
import json
from dataclasses import replace
import shutil
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_tp_sl_v163 import ID, MINUTE, prepare, levels_for, execute
from engine.live.data.quant_features_execution_v164 import ORDERS, entry_orders, at_horizon, Executions

VERSION='UQ_PORTFOLIO_V168C5'
DAY=86400000
HORIZONS=(1,3,5,10,15,20,30,45,60,90,120)
METRICS=('return_pct','dd_close_pct','trades','win_pct','mean_trade_pct','days_traded','skipped_capacity','skipped_symbol')
PRE_ORDER={'Mayor volumen relativo':('volume_rel20',False),'Mayor impulso ATR':('impulse_atr',False),'Menor delta alineado 24':('aligned_delta_pct_24',True)}
KEY=('exit_min','tp_pct','sl_pct','slots') # zero/zero = time only; stop magnitude positive internally

try:
    from numba import njit
    ACCEL='numba'
except Exception:
    ACCEL='python'
    def njit(*args,**kwargs):
        return lambda f:f


def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def write_json(path,obj):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2,allow_nan=False));tmp.replace(path)


@njit(cache=True)
def portfolio(entry,release,sym,net,k):
    """Native V164 sleeve policy, chronological release; ordered inputs. No leverage."""
    cash=np.full(k,100./k); stamp=np.full(k,-1,np.int64); active=np.zeros(k,np.bool_)
    symbols=np.full(k,-1,np.int64); pnl=np.zeros(k);equity=100.;peak=100.;dd=0.
    trades=0;wins=0;total=0.;days=0;last_day=-1;skip_cap=0;skip_sym=0
    for i in range(len(entry)+1):
        now=entry[i] if i<len(entry) else np.int64(9223372036854775807)
        while True:
            t=np.int64(9223372036854775807)
            for j in range(k):
                if active[j] and stamp[j]<t:t=stamp[j]
            if t>now or t==np.int64(9223372036854775807):break
            for j in range(k):
                if active[j] and stamp[j]==t:
                    equity+=pnl[j];cash[j]=max(0.,cash[j]+pnl[j]);active[j]=False
            peak=max(peak,equity);dd=max(dd,100*(1-equity/peak))
        if i==len(entry):break
        occupied=False
        for j in range(k):
            if active[j] and symbols[j]==sym[i]:occupied=True
        if occupied:
            skip_sym+=1;continue
        slot=-1
        for j in range(k):
            if not active[j] and cash[j]>0 and (slot<0 or stamp[j]<stamp[slot]):slot=j
        if slot<0:
            skip_cap+=1;continue
        active[slot]=True;stamp[slot]=release[i];symbols[slot]=sym[i]
        pnl[slot]=cash[slot]*max(-1.,net[i]/100)
        trades+=1;wins+=net[i]>0;total+=net[i]
        day=now//86400000
        if day!=last_day:days+=1;last_day=day
    return (equity-100,dd,trades,100*wins/trades if trades else np.nan,total/trades if trades else np.nan,days,skip_cap,skip_sym)


def fills(paths,ti,si,fee,slip):
    """Vectorized equivalent of V163; -1,-1 explicitly time only."""
    h=paths.horizon;p=paths.cases.entry_price.to_numpy(float);sign=np.where(paths.cases.direction.eq('LONG'),1,-1)
    if ti==-1 and si==-1:
        price=paths.cases.horizon_close.to_numpy(float);offset=np.full(len(p),h-1)
    else:
        t=paths.target_minute[:,ti];s=paths.stop_minute[:,si];tie=(t==s)&(t<h)
        tp=(t<s)|(tie&paths.target_at_open[:,ti]);sl=(s<t)|(tie&~tp)
        price=np.where(tp,p+sign*p*paths.levels[ti]/100,np.where(sl,paths.stop_fill[:,si],paths.cases.horizon_close.to_numpy(float)))
        offset=np.minimum(np.minimum(t,s),h-1)
    ratio=price/p;net=100*sign*(ratio-1)-(fee+slip)*(1+ratio)/100
    release=paths.cases.entry_ms.to_numpy(np.int64)+(offset+1)*MINUTE
    if not np.isfinite(net).all():raise ValueError('Invalid return')
    return release,net


def ordered_indices(paths, mask, order):
    if order in ORDERS:
        ix=entry_orders(paths.cases,[order])[order]
    else:
        field,ascending=PRE_ORDER[order]
        z=paths.cases.reset_index(drop=True).copy();z[field]=pd.to_numeric(z[field],errors='coerce').replace([np.inf,-np.inf],np.nan)
        ix=z.sort_values(['entry_ms',field,'symbol','pair_id'],ascending=[True,ascending,True,True],na_position='last').index.to_numpy()
    return ix[mask[ix]]


def evaluate(paths,horizons,slots,mask,order,fee,slip,selected=None):
    """Full grid or exact frozen keys. Compute first touches once in prepare()."""
    ix=ordered_indices(paths,mask,order)
    paths=replace(paths,cases=paths.cases.iloc[ix].reset_index(drop=True),**{k:getattr(paths,k)[ix] for k in ('target_minute','stop_minute','target_at_open','stop_at_open','stop_fill')})
    entry=paths.cases.entry_ms.to_numpy(np.int64);sym=pd.factorize(paths.cases.symbol)[0].astype(np.int64)
    levels=paths.levels.tolist();rows=[]
    event_starts=np.r_[0,np.flatnonzero(np.diff(entry))+1] if len(entry) else np.empty(0,dtype=int)
    event_sizes=np.diff(np.r_[event_starts,len(entry)])
    for h in horizons:
        window=at_horizon(paths,h)
        pairs=[(0.,0.),*itertools.product(levels,levels)] if selected is None else sorted({(t,s) for hh,t,s,k in selected if hh==h})
        for t,s in pairs:
            release,net=fills(window,levels.index(t) if t else -1,levels.index(s) if s else -1,fee,slip)
            rr,nn=release,net
            event_mean=float(np.mean(np.add.reduceat(nn,event_starts)/event_sizes)) if len(nn) else np.nan
            mean=float(nn.mean()) if len(nn) else np.nan
            for k in slots:
                key=(h,t,s,k)
                if selected is not None and key not in selected:continue
                result=portfolio(entry,rr,sym,nn,k)
                rows.append((*key,*result,mean,event_mean,len(event_starts)))
    return pd.DataFrame(rows,columns=[*KEY,*METRICS,'mean_signal_pct','mean_event_pct','events'])


def audit_frozen(paths,mask,order,fee,slip,keys):
    ix=ordered_indices(paths,mask,order);levels=paths.levels.tolist();rows=[]
    for h,t,s,k in sorted(keys):
        w=at_horizon(paths,h)
        if t==0 and s==0:
            release,net=fills(w,-1,-1,fee,slip)
            trades=w.cases[ID].copy();trades['capital_libre_ms']=release;trades['neto_pct']=net;trades['resultado']='Tiempo'
        else:trades=execute(w,levels.index(t),levels.index(s),fee,slip,detail=True)
        trades=trades.iloc[ix].reset_index(drop=True)
        metrics,ledger=Executions(trades).account(np.arange(len(trades)),k,True,detail=True)
        if len(ledger):
            audit=trades.join(ledger);taken=audit[audit.decision.eq('Ejecutada')];skipped=audit[~audit.decision.eq('Ejecutada')]
            daily=taken.groupby(taken.capital_libre_ms//DAY).aporte_neto.sum()
            om=float(skipped.neto_pct.mean()) if len(skipped) else np.nan
            omwin=float(100*skipped.neto_pct.gt(0).mean()) if len(skipped) else np.nan
        else:daily=pd.Series(dtype=float);om=omwin=np.nan
        rows.append(dict(zip(KEY,(h,t,s,k)))|dict(native_return_pct=metrics['retorno_cuenta_pct'],native_dd_pct=metrics['drawdown_cierres_pct'],native_trades=metrics['operaciones'],omitted_mean_pct=om,omitted_win_pct=omwin,realized_positive_days=int(daily.gt(0).sum()),realized_negative_days=int(daily.lt(0).sum()),worst_realized_day_pct=float(daily.min()) if len(daily) else np.nan))
    return pd.DataFrame(rows)


def neighborhood(grid,horizons,levels,slots,min_ops,min_days):
    """Axis-adjacent settings in DEV only. Time-only separated from barrier grid."""
    g=grid.copy();lookup={tuple(r[:4]):(r[4],r[5],r[6]) for r in g[[*KEY,'return_pct','trades','days_traded']].itertuples(index=False,name=None)}
    axes=(list(horizons),list(levels),list(levels),list(slots));counts=[];fractions=[];worst=[]
    for key in g[list(KEY)].itertuples(index=False,name=None):
        vals=[]
        for axis,allowed in enumerate(axes):
            if key[1]==0 and axis in (1,2):continue
            i=allowed.index(key[axis]);
            for q in (i-1,i+1):
                if 0<=q<len(allowed):
                    near=list(key);near[axis]=allowed[q];v=lookup.get(tuple(near))
                    if v is not None:vals.append(v)
        counts.append(len(vals));fractions.append(sum(v[0]>0 and v[1]>=min_ops and v[2]>=min_days for v in vals)/len(vals) if vals else np.nan)
        worst.append(min(v[0] for v in vals) if vals else np.nan)
    g['neighbors']=counts;g['neighbors_positive_fraction']=fractions;g['neighbor_worst_pct']=worst
    return g


def select_dev(grid,top,min_ops,min_days):
    g=grid[grid.trades.ge(min_ops)&grid.days_traded.ge(min_days)&grid.return_pct.gt(0)].copy()
    # Prefer broad positive neighborhoods, then DEV return. No CHECK input.
    return g.sort_values(['neighbors_positive_fraction','return_pct','dd_close_pct',*KEY],ascending=[False,False,True,True,True,True,True],na_position='last').head(top)


def load_parent(root,manifest,par,tfs,sides,profiles,patterns):
    p=Path(par['path'])/'summary.json'
    if sha(p)!=par['summary_sha256']:raise ValueError('Parent hash mismatch')
    parent=json.loads(p.read_text());cols=[*ID[:2],*ID[3:],'tf',*['cohort_'+x for x in profiles],*patterns,*[x[0] for x in PRE_ORDER.values()]]
    parts=[]
    for symbol in manifest['symbols']:
        rel=f"cases/{par['name']}/{symbol}.csv.gz";f=root/rel
        if sha(f)!=manifest['file_hashes'][rel]:raise ValueError('Case shard hash mismatch '+rel)
        z=pd.read_csv(f,usecols=lambda x:x in cols)
        if not len(z):continue
        if set(cols)-set(z):raise ValueError('Missing columns '+str(set(cols)-set(z)))
        if not z.symbol.eq(symbol).all():raise ValueError('Symbol mismatch')
        z=z[z.tf.isin(tfs)&z.direction.isin(sides)].copy()
        z['periodo']=''
        for name,l,r in [('dev',parent['calibration_end_ms'],parent['development_end_ms']),('check',parent['development_end_ms'],parent['end_ms'])]:
            z.loc[z.close_ms.gt(max(l,manifest['start_ms']))&z.close_ms.le(min(r,manifest['end_ms'])),'periodo']=name
        parts.append(z[z.periodo.ne('')])
    return parent,pd.concat(parts,ignore_index=True) if parts else pd.DataFrame(columns=[*cols,'periodo'])


def run_context(folder,frame,parent,manifest,args,horizons,slots,patterns,context,loader=None):
    folder.mkdir();levels=levels_for(args.step)
    end={'dev':min(manifest['end_ms'],parent['development_end_ms']),'check':min(manifest['end_ms'],parent['end_ms'])}
    if loader is None:
        from engine.live.data.rsi_market_history_v351 import load_symbol
        from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
        dataset=Path(parent['dataset']);plan=json.loads((dataset/'plan.json').read_text())
        def loader(sym):
            grid,meta=load_symbol(dataset,plan,sym)
            if meta['sha256']!=parent['source_hashes'][sym]:raise ValueError('History hash mismatch '+sym)
            return grid,plan['origin_ms'],valid_ohlcv(grid)
    paths=prepare(frame[ID],max(horizons),levels,loader,end,close_at=horizons)
    joined=paths.cases[ID].merge(frame,on=ID,validate='one_to_one',how='left',sort=False)
    if len(joined)!=len(paths.cases):raise ValueError('Identity mismatch')
    for field,_ in PRE_ORDER.values():
        if field in joined:paths.cases[field]=joined[field].to_numpy()
    paths.excluded.to_csv(folder/'exclusions.csv',index=False)
    coverage=[];final=[];frozen=[];dev_rows=0
    for pat in ['BASELINE',*patterns]:
        mask=np.ones(len(joined),bool) if pat=='BASELINE' else joined[pat].eq(1).to_numpy()
        masks={p:mask&joined.periodo.eq(p).to_numpy() for p in ('dev','check')}
        counts={p:int(m.sum()) for p,m in masks.items()}
        assets={p:int(joined.loc[m,'symbol'].nunique()) for p,m in masks.items()}
        raw={p:int((frame.periodo.eq(p)&(True if pat=='BASELINE' else frame[pat].eq(1))).sum()) for p in masks}
        unknown={p:0 if pat=='BASELINE' else int((frame.periodo.eq(p)&~frame[pat].isin([0,1])).sum()) for p in masks}
        eligible=counts['dev']>=args.min_cases and assets['dev']>=args.min_assets
        coverage.append(dict(**context,pattern=pat,**{f'{q}_{p}':v[p] for q,v in [('raw',raw),('replayed',counts),('assets',assets),('unknown',unknown)] for p in masks},dev_eligible=bool(eligible)))
        if not eligible:continue
        if hasattr(args,'reserve_gib') and shutil.disk_usage(folder).free<args.reserve_gib*1024**3:raise ValueError('Disk reserve')
        print('C5',context,pat,'DEV',counts['dev'],flush=True)
        dev=evaluate(paths,horizons,slots,masks['dev'],args.order,args.fee,args.slip)
        dev=neighborhood(dev,horizons,levels.tolist(),slots,args.min_ops,args.min_days)
        dev_rows+=len(dev);dev.to_csv(folder/f'dev_{pat}.csv.gz',index=False,compression='gzip')
        picks=select_dev(dev,args.top,args.min_ops,args.min_days).assign(selection='DEV_SELECTED')
        # Reference fixed before reading CHECK: TP5/SL2 at 60m for slots 1,5,10, if available.
        ref=dev[dev.exit_min.eq(60)&dev.tp_pct.eq(5)&dev.sl_pct.eq(2)&dev.slots.isin([1,5,10])].assign(selection='REFERENCE')
        chosen=pd.concat([picks,ref]).drop_duplicates(list(KEY));chosen=chosen.assign(pattern=pat,**context)
        frozen.append(chosen)
    if frozen:
        freeze=pd.concat(frozen,ignore_index=True)
    else:freeze=pd.DataFrame(columns=[*KEY,'pattern','selection',*context])
    freeze.to_csv(folder/'frozen_dev.csv',index=False) # written before CHECK replay
    for pat,chosen in freeze.groupby('pattern',sort=False):
        mask=joined.periodo.eq('check').to_numpy()&(np.ones(len(joined),bool) if pat=='BASELINE' else joined[pat].eq(1).to_numpy())
        keys=set(chosen[list(KEY)].itertuples(index=False,name=None))
        check=evaluate(paths,horizons,slots,mask,args.order,args.fee,args.slip,keys)
        merged=chosen.merge(check,on=list(KEY),suffixes=('_dev','_check'),validate='one_to_one')
        for period,pmask in [('dev',joined.periodo.eq('dev').to_numpy()&(np.ones(len(joined),bool) if pat=='BASELINE' else joined[pat].eq(1).to_numpy())),('check',mask)]:
            audit=audit_frozen(paths,pmask,args.order,args.fee,args.slip,keys)
            audit=audit.rename(columns={c:c+'_'+period for c in audit.columns if c not in KEY})
            merged=merged.merge(audit,on=list(KEY),validate='one_to_one')
            if not (np.allclose(merged['native_return_pct_'+period],merged['return_pct_'+period],rtol=0,atol=1e-8) and np.allclose(merged['native_dd_pct_'+period],merged['dd_close_pct_'+period],rtol=0,atol=1e-8) and merged['native_trades_'+period].eq(merged['trades_'+period]).all()):raise ValueError('Accelerated replay differs from native simulator')
        merged['check_eligible']=int(mask.sum())>=args.min_cases and joined.loc[mask,'symbol'].nunique()>=args.min_assets
        merged['check_eligible'] &= merged.trades_check.ge(args.min_ops)&merged.days_traded_check.ge(args.min_days)
        merged['dev_eligible']=merged.trades_dev.ge(args.min_ops)&merged.days_traded_dev.ge(args.min_days)
        merged['positive_both']=merged.dev_eligible&merged.check_eligible&merged.return_pct_dev.gt(0)&merged.return_pct_check.gt(0)
        final.append(merged)
    results=pd.concat(final,ignore_index=True) if final else pd.DataFrame(columns=[*KEY,'pattern','selection',*context,'return_pct_dev','return_pct_check','positive_both','check_eligible'])
    results.to_csv(folder/'finalists.csv',index=False)
    pd.DataFrame(coverage).to_csv(folder/'coverage.csv',index=False)
    return dict(context=context,dev_scenarios=dev_rows,check_scenarios=len(results),population=len(frame),replayed=len(paths.cases),excluded=len(paths.excluded))


def csv_list(value,cast=str):return [cast(x.strip()) for x in value.split(',') if x.strip()]


def main():
    from engine.live.data.quant_features_confluence_v16 import VERSION as SOURCE_VERSION, PATTERNS
    from engine.live.data.quant_features_confluence_audit_v16 import PROFILES_ALL
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True);p.add_argument('--out',required=True)
    p.add_argument('--tf',default='15');p.add_argument('--side',choices=['LONG','SHORT','BOTH'],default='LONG');p.add_argument('--cohort',default='M1>=5');p.add_argument('--patterns',default='ALL')
    p.add_argument('--step',type=float,choices=[.25,.5,1.],default=.25);p.add_argument('--horizons',default=','.join(map(str,HORIZONS)));p.add_argument('--slots',default=','.join(map(str,range(1,11))))
    p.add_argument('--fee',type=float,default=4);p.add_argument('--slip',type=float,default=1);p.add_argument('--order',choices=(*ORDERS,*PRE_ORDER),default=ORDERS[2]);p.add_argument('--min-cases',type=int,default=50);p.add_argument('--min-assets',type=int,default=10);p.add_argument('--min-days',type=int,default=5);p.add_argument('--min-ops',type=int,default=20);p.add_argument('--top',type=int,default=5);p.add_argument('--reserve-gib',type=float,default=2);p.add_argument('--allow-slow',action='store_true')
    a=p.parse_args();root=Path(a.run).resolve();out=Path(a.out).resolve();m=json.loads((root/'summary.json').read_text())
    if m['version']!=SOURCE_VERSION or m['phase']!='COMPLETE' or (root/'RUNNING').exists() or sha(root/'plan.json')!=m['plan_sha256']:raise ValueError('Source manifest invalid')
    tfs=sorted(set(m['tfs'] if a.tf=='ALL' else csv_list(a.tf,int)));sides=['LONG','SHORT'] if a.side=='BOTH' else [a.side]
    profiles=list(PROFILES_ALL) if a.cohort=='ALL_PROFILES' else csv_list(a.cohort);patterns=list(PATTERNS) if a.patterns=='ALL' else csv_list(a.patterns)
    horizons=sorted(set(csv_list(a.horizons,int)));slots=sorted(set(csv_list(a.slots,int)))
    if not tfs or not set(tfs)<=set(m['tfs']) or not profiles or not set(profiles)<=set(PROFILES_ALL) or not patterns or not set(patterns)<=set(PATTERNS) or len(set(patterns))!=len(patterns):raise ValueError('Unknown context')
    if not horizons or not set(horizons)<=set(HORIZONS) or not slots or not set(slots)<=set(range(1,11)) or min(a.min_cases,a.min_assets,a.min_days,a.min_ops,a.top)<1 or not np.isfinite([a.fee,a.slip,a.reserve_gib]).all() or min(a.fee,a.slip)<0 or a.fee+a.slip>=10000 or a.reserve_gib<1:raise ValueError('Invalid parameters')
    theoretical=(len(levels_for(a.step))**2+1)*len(horizons)*len(slots)*(len(patterns)+1)*len(tfs)*len(sides)*len(profiles)
    if ACCEL=='python' and theoretical>100000 and not a.allow_slow:raise ValueError('Numba no disponible. Usá paso 1 / menos contextos para piloto o instalá numba en el entorno de investigación. --allow-slow permite Python puro.')
    if shutil.disk_usage(out.parent).free<a.reserve_gib*1024**3:raise ValueError('Disk reserve')
    out.mkdir();(out/'RUNNING').touch(); source_sha=sha(root/'summary.json')
    config=dict(version=VERSION,source=str(root),source_sha256=source_sha,config=vars(a),horizons=horizons,slots=slots,patterns=patterns,acceleration=ACCEL,theoretical_dev=theoretical,mode='OFFLINE_EXPLORATORY_REUSED_PERIODS',selection='DEV positive + minimum operations/days; neighbor fraction then return; CHECK frozen only; common max horizon; no funding; one position per symbol')
    config['code_hashes']={p.name:sha(p) for p in [Path(__file__),Path(__file__).with_name('quant_features_tp_sl_v163.py'),Path(__file__).with_name('quant_features_execution_v164.py')]}
    write_json(out/'plan.json',config);summaries=[];all_final=[]
    for par in m['parents']:
        parent,frame=load_parent(root,m,par,tfs,sides,profiles,patterns)
        for tf,side,profile in itertools.product(tfs,sides,profiles):
            sub=frame[frame.tf.eq(tf)&frame.direction.eq(side)&frame['cohort_'+profile].eq(True)].reset_index(drop=True)
            if sub.empty:continue
            if shutil.disk_usage(out).free<a.reserve_gib*1024**3:raise ValueError('Disk reserve')
            ctx=dict(run=par['name'],tf=tf,direction=side,profile=profile);folder=out/f'context_{len(summaries):03d}'
            record=run_context(folder,sub,parent,m,a,horizons,slots,patterns,ctx);record['folder']=folder.name;record['parent_sha256']=par['summary_sha256'];summaries.append(record)
            all_final.append(pd.read_csv(folder/'finalists.csv'))
    result=pd.concat(all_final,ignore_index=True) if all_final else pd.DataFrame(columns=[*KEY,'pattern','return_pct_dev','return_pct_check','positive_both','selection','check_eligible'])
    result.to_csv(out/'finalists.csv',index=False)
    files={str(f.relative_to(out)):sha(f) for f in sorted(out.rglob('*')) if f.is_file() and f.name!='RUNNING'}
    write_json(out/'summary.json',dict(**config,phase='COMPLETE',contexts=summaries,dev_scenarios=sum(x['dev_scenarios'] for x in summaries),check_scenarios=len(result),file_hashes=files))
    (out/'RUNNING').unlink();print('UQ168C5_COMPLETE',flush=True)

if __name__=='__main__':main()

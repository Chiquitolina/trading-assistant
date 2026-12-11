"""Offline CVD/volume dynamics. Frozen V1.6 data; independent causal entry policies."""
import argparse
import json
import hashlib
import shutil
from pathlib import Path
import numpy as np
import pandas as pd

STEP=60_000
DAY=1440*STEP
WINDOWS=(1,3,5,10,15,24,48,96,120)
KEY=['symbol','pair_id','tf','direction','close_ms','entry_ms']
POLICIES=('E1_ORIGINAL','E2_DELTA','E3_VOLUME_DELTA','E4_CVD_RANGE_BREAK','E5_JOINT_RANGE_BREAK')
VERSION='UQ_CVD_VOLUME_V168_C3'


def sha(p):
    with Path(p).open('rb') as f:
        h=hashlib.sha256()
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
        return h.hexdigest()


def source(root,parent_name=None):
    root=Path(root).resolve();m=json.loads((root/'summary.json').read_text())
    if m['version']!='UQ_CONFLUENCE_V16' or m['phase']!='COMPLETE' or (root/'RUNNING').exists() or sha(root/'plan.json')!=m['plan_sha256']:
        raise ValueError('Fuente V1.6 no verificable')
    plan=json.loads((root/'plan.json').read_text());options=[]
    for p in m['parents']:
        path=Path(p['path']);s=json.loads((path/'summary.json').read_text())
        if sha(path/'summary.json')!=p['summary_sha256'] or s['dataset_sha256']!=m['dataset_sha256'] or s['phase']!='COMPLETE' or (path/'RUNNING').exists():raise ValueError('Padre inválido')
        if 1 in s['tfs'] and (parent_name is None or p['name']==parent_name):options.append((p,s))
    if len(options)!=1:raise ValueError('Se requiere un padre 1m inequívoco')
    p,s=options[0]
    # Reuse exact reconciliation code of the frozen run, not an unverified newer implementation.
    for name in ('quant_features_orderflow_v151.py','quant_features_orderflow_v14.py','quant_features_footprint_v13.py','rsi_pump_divergence_v2.py','rsi_market_history_v351.py','rsi_market_core.py'):
        if sha(Path(__file__).parent/name)!=m['code_hashes'][name]:raise ValueError('Código de fuente cambiado: '+name)
    return m,plan,p,s


def load_grid(m,s,symbol):
    from engine.live.data.rsi_market_history_v351 import load_symbol
    ds=Path(m['dataset']);dp=json.loads((ds/'plan.json').read_text());g,meta=load_symbol(ds,dp,symbol)
    if meta['sha256']!=s['source_hashes'][symbol]:raise ValueError('Hash NPZ distinto del padre')
    return g,int(dp['origin_ms'])


def read_flow(m,plan,symbol,grid,origin,first,last):
    """Only frozen day hashes; do not fill originally absent archives or read outside source span."""
    from engine.live.data.quant_features_orderflow_v151 import reconstruct_compare
    start=max(int(m['start_ms']),((int(first)-STEP)//DAY)*DAY)
    end=min(int(m['end_ms']),((int(last)-1)//DAY+1)*DAY)
    last=min(int(last),end);first=max(int(first),start+STEP)
    if first>last or start>=end:raise ValueError('Ventana fuera de la corrida')
    a=max(0,(start-origin)//STEP-1);z=min(len(grid),(last-origin)//STEP)
    if z<=a:raise ValueError('Sin velas fuente')
    base=origin+a*STEP
    _,direct,_,_=reconstruct_compare(grid[a:z],base,[1],m['root'],symbol,plan['archives'][symbol],start,end)
    t=base+(np.arange(z-a)+1)*STEP
    price=pd.DataFrame(grid[a:z,:4],columns=['price_open','price_high','price_low','price_close']);price['close_ms']=t
    price=price[price.close_ms.between(first,last)]
    f=price.merge(direct[1],on='close_ms',how='left',validate='one_to_one')
    return features(f)


def features(f):
    """Strict trailing windows on continuous reconciled minute bars. Quote USDT throughout."""
    f=f.copy().reset_index(drop=True)
    if len(f)>1 and not np.all(np.diff(f.close_ms.to_numpy(np.int64))==STEP):raise ValueError('Minutos discontinuos')
    b=pd.to_numeric(f.buy_quote,errors='coerce');s=pd.to_numeric(f.sell_quote,errors='coerce')
    valid=f.valid.eq(True)&np.isfinite(b)&np.isfinite(s)&b.ge(0)&s.ge(0)&np.isfinite(f[['price_open','price_high','price_low','price_close']]).all(axis=1)&f.price_open.gt(0)&f.price_close.gt(0)
    b=b.where(valid);s=s.where(valid);v=b+s;d=b-s;ref=v.shift(1).rolling(20,min_periods=20).mean().where(lambda x:x>0)
    f['valid']=valid;f['volume_quote']=v;f['delta_quote']=d;f['volume_rel20']=v/ref;f['delta_rel20']=d/ref
    f['delta_pct']=100*d/v.where(v>0);f['buy_pct']=100*b/v.where(v>0)
    r=100*(f.price_close/f.price_open-1).where(valid);f['price_return_pct']=r
    f['price_per_abs_delta_ref']=r/f.delta_rel20.abs().where(f.delta_rel20.abs()>=.1)
    f['delta_accel_ref']=f.delta_rel20-f.delta_rel20.shift(1)
    # Local CVD segments restart at gaps: levels are not comparable across segments.
    f['cvd_segment_quote']=d.groupby((~valid).cumsum()).cumsum()
    prior_range=(100*(f.price_high-f.price_low)/f.price_open).where(valid).shift(1).rolling(20,min_periods=20).mean()
    f['price_progress_vs_range20']=r/prior_range.where(prior_range>0)
    f['spike_buy']=(f.volume_rel20.ge(2)&f.delta_pct.ge(20)).where(f.volume_rel20.notna()&f.delta_pct.notna())
    f['spike_sell']=(f.volume_rel20.ge(2)&f.delta_pct.le(-20)).where(f.volume_rel20.notna()&f.delta_pct.notna())
    for name,sg in [('buy',1),('sell',-1)]:
        known=f['spike_'+name].notna()&f.price_progress_vs_range20.notna()
        f['initiative_'+name]=((f['spike_'+name].eq(True))&(sg*f.price_progress_vs_range20).gt(.25)).where(known)
        f['absorption_proxy_'+name]=(f['spike_'+name].eq(True)&(sg*f.price_progress_vs_range20).le(.25)).where(known)
        f['persistence_'+name+'_3']=(sg*d).gt(0).rolling(3,min_periods=3).sum().where(d.rolling(3).count().eq(3))
    d3=d.rolling(3,min_periods=3).sum();q3=v.rolling(3,min_periods=3).sum();pressure=100*d3/q3.where(q3>0);prior=pressure.shift(3)
    f['flip_sell_to_buy']=(prior.le(-20)&pressure.ge(20)).where(prior.notna()&pressure.notna())
    f['flip_buy_to_sell']=(prior.ge(20)&pressure.le(-20)).where(prior.notna()&pressure.notna())
    out={}
    for n in WINDOWS:
        q=v.rolling(n,min_periods=n).sum();dd=d.rolling(n,min_periods=n).sum()
        out[f'delta_pct_{n}']=100*dd/q.where(q>0)
        out[f'delta_sum_{n}']=dd
        if n>=3:
            # Signed and absolute Delta correlation, not correlation with cumulative level.
            out[f'corr_volume_delta_{n}']=v.rolling(n,min_periods=n).corr(d).clip(-1,1).where(v.rolling(n).std().gt(0)&d.rolling(n).std().gt(0))
            out[f'corr_volume_abs_delta_{n}']=v.rolling(n,min_periods=n).corr(d.abs()).clip(-1,1).where(v.rolling(n).std().gt(0)&d.abs().rolling(n).std().gt(0))
    for lag in (1,3):
        # At t, pairs (Delta[t-lag], return[t]) in the trailing 24 pairs.
        complete_lag=d.rolling(24+lag,min_periods=24+lag).count().eq(24+lag)
        out[f'corr_delta_leads_price_{lag}_24']=d.shift(lag).rolling(24,min_periods=24).corr(r).clip(-1,1).where(complete_lag&d.shift(lag).rolling(24).std().gt(0)&r.rolling(24).std().gt(0))
        out[f'corr_volume_leads_delta_{lag}_24']=v.shift(lag).rolling(24,min_periods=24).corr(d).clip(-1,1).where(complete_lag&v.shift(lag).rolling(24).std().gt(0)&d.rolling(24).std().gt(0))
    # CVD range break: current CVD vs prior 10 CLOSED CVD levels, same segment only.
    cv=d.fillna(0).cumsum();cv=cv.where(valid);complete=d.rolling(11,min_periods=11).count().eq(11)
    for side,sg in [('LONG',1),('SHORT',-1)]:
        out[f'cvd_break_{side}']=((sg*cv)>(sg*cv).shift(1).rolling(10,min_periods=10).max()).where(complete)
        p=f.price_high if sg==1 else -f.price_low
        out[f'price_break_{side}']=((sg*f.price_close)>p.where(valid).shift(1).rolling(10,min_periods=10).max()).where(complete)
    result=pd.concat([f,pd.DataFrame(out,index=f.index)],axis=1)
    numeric=result.select_dtypes(include=[np.number]).columns
    result[numeric]=result[numeric].replace([np.inf,-np.inf],np.nan)
    return result


def snapshot_columns():
    base=['valid','volume_quote','delta_quote','volume_rel20','delta_rel20','delta_pct','buy_pct','price_return_pct','price_per_abs_delta_ref','delta_accel_ref','spike_buy','spike_sell','price_progress_vs_range20','initiative_buy','initiative_sell','absorption_proxy_buy','absorption_proxy_sell','persistence_buy_3','persistence_sell_3','flip_sell_to_buy','flip_buy_to_sell']
    for n in WINDOWS:
        base.extend([f'delta_pct_{n}',f'delta_sum_{n}'])
        if n>=3:base.extend([f'corr_volume_delta_{n}',f'corr_volume_abs_delta_{n}'])
    for lag in (1,3):base.extend([f'corr_delta_leads_price_{lag}_24',f'corr_volume_leads_delta_{lag}_24'])
    return base+['cvd_break_LONG','price_break_LONG','cvd_break_SHORT','price_break_SHORT']


def inspect_case(row,f,wait,period_end):
    """Entry policy first qualifying close; gap before trigger => unknown, never bridge it."""
    ident={k:row[k] for k in KEY};t=int(row['close_ms']);delay=int(row['entry_ms'])-t;side=row['direction']
    if side not in ('LONG','SHORT') or delay<STEP or delay%STEP:raise ValueError('Identidad / delay de entrada inválido')
    sg=1 if side=='LONG' else -1
    idx=f.index[f.close_ms.eq(t)];i=int(idx[0]) if len(idx)==1 else None
    snap=dict(ident,asof_ms=t)
    for k in snapshot_columns():snap['cvv_'+k]=f.at[i,k] if i is not None else np.nan
    # Gap-aware time since last known spike; no claim if history stops at a gap.
    for side_name in ('buy','sell'):
        lag=np.nan
        if i is not None:
            for j in range(i,max(-1,i-120),-1):
                v=f.at[j,'spike_'+side_name]
                if pd.isna(v):break
                if bool(v):lag=i-j;break
        snap['cvv_last_'+side_name+'_spike_lag']=lag
    events=[dict(ident,policy=POLICIES[0],status='TRIGGERED',trigger_ms=t,policy_entry_ms=t+delay,lag_min=0)]
    for policy in POLICIES[1:]:
        status='NO_TRIGGER';stamp=None
        for j in range(1,wait+1):
            q=t+j*STEP
            if q+delay>period_end:status='CENSORED_PERIOD';break
            if i is None or i+j>=len(f) or int(f.at[i+j,'close_ms'])!=q or not bool(f.at[i+j,'valid']) or (j==1 and not bool(f.at[i,'valid'])):
                status='UNKNOWN_FLOW';break
            x=f.iloc[i+j];dp=sg*x.delta_pct;dr=sg*x.delta_rel20
            if policy==POLICIES[1]:args=[dp,dr];hit=lambda:dp>=20 and dr>=.5
            elif policy==POLICIES[2]:args=[dp,x.volume_rel20];hit=lambda:dp>=20 and x.volume_rel20>=2
            elif policy==POLICIES[3]:args=[x['cvd_break_'+side]];hit=lambda:bool(args[0])
            else:args=[x['cvd_break_'+side],x['price_break_'+side]];hit=lambda:all(args)
            if any(pd.isna(v) for v in args):status='UNKNOWN_FEATURE';break
            if hit():stamp=q;status='TRIGGERED';break
        events.append(dict(ident,policy=policy,status=status,trigger_ms=stamp,policy_entry_ms=stamp+delay if stamp is not None else None,lag_min=(stamp-t)//STEP if stamp is not None else None))
    return snap,events


def run_batch(root,out,symbols=None,side='BOTH',cohort='ALL',wait=15,reserve_gib=5):
    from engine.live.data.quant_features_tp_sl_v163 import prepare,execute
    from engine.live.data.quant_features_execution_v164 import Executions,entry_orders,ORDERS
    from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
    from engine.live.data.quant_features_orderflow_audit_v14 import atomic_json
    root=Path(root).resolve();out=Path(out).resolve();m,plan,p,s=source(root)
    if any(out==x or out in x.parents or x in out.parents for x in [root,Path(m['dataset']).resolve(),Path(m['root']).resolve(),Path(p['path']).resolve()]):raise ValueError('Salida solapa fuente')
    if out.exists():raise ValueError('Salida ya existe; usar otro nombre (sin sobrescribir)')
    syms=sorted(set(symbols or m['symbols']));
    if not syms or not set(syms)<=set(m['symbols']) or not 1<=wait<=60 or cohort not in m['cohorts'] or reserve_gib<5:raise ValueError('Parámetros inválidos')
    out.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(out.parent).free<reserve_gib*1024**3:raise ValueError('Espacio libre insuficiente')
    out.mkdir();(out/'RUNNING').touch();(out/'shards').mkdir()
    meta=dict(version=VERSION,source=str(root),source_sha256=sha(root/'summary.json'),parent=p['name'],parent_sha256=p['summary_sha256'],dataset_sha256=m['dataset_sha256'],symbols=syms,side=side,cohort=cohort,wait=wait,reference_exit=dict(tp=4,sl=2,horizon=30,fee_bps=4,slip_bps=1),code_sha256=sha(__file__))
    atomic_json(out/'plan.json',meta);hashes={};coverage=[];all_trades=[];counts=[]
    ends={'dev':min(s['development_end_ms'],m['end_ms']),'check':min(s['end_ms'],m['end_ms'])}
    start=max(s['calibration_end_ms'],m['start_ms'])
    for k,sym in enumerate(syms,1):
        if shutil.disk_usage(out).free<reserve_gib*1024**3:raise ValueError('PAUSED_LOW_DISK: '+sym)
        rel=f'cases/{p["name"]}/{sym}.csv.gz';path=root/rel
        if sha(path)!=m['file_hashes'][rel]:raise ValueError('Caso alterado '+sym)
        c=pd.read_csv(path,usecols=lambda x:x in KEY+['cohort_'+cohort],dtype={'pair_id':str})
        c=c[c.tf.eq(1)&c['cohort_'+cohort].eq(True)&c.close_ms.gt(start)&c.close_ms.le(ends['check'])]
        if side!='BOTH':c=c[c.direction.eq(side)]
        if c.duplicated(KEY).any():raise ValueError('Identidad duplicada '+sym)
        if c.empty:
            coverage.append(dict(symbol=sym,cases=0));print(f'C3 {k}/{len(syms)} {sym} cases=0',flush=True);continue
        g,origin=load_grid(m,s,sym)
        f=read_flow(m,plan,sym,g,origin,int(c.close_ms.min())-140*STEP,min(ends['check'],int(c.close_ms.max())+wait*STEP))
        snapshots=[];events=[]
        for row in c.to_dict('records'):
            period='dev' if row['close_ms']<=ends['dev'] else 'check';a,b=inspect_case(row,f,wait,ends[period]);snapshots.append(dict(a,periodo=period));events.extend(dict(e,periodo=period) for e in b)
        sf=pd.DataFrame(snapshots);ev=pd.DataFrame(events);valid=valid_ohlcv(g);tr=[];excluded=[]
        counts.append(ev.groupby(['policy','direction','periodo','status']).size().rename('count').reset_index())
        for policy,sub in ev[ev.status.eq('TRIGGERED')].groupby('policy'):
            cand=sub.copy();cand['original_close_ms']=cand.close_ms;cand['original_entry_ms']=cand.entry_ms;cand['close_ms']=cand.trigger_ms.astype('int64');cand['entry_ms']=cand.policy_entry_ms.astype('int64')
            pp=prepare(cand,30,np.array([2.,4.]),lambda _: (g,origin,valid),ends)
            detail=execute(pp,1,0,4,1,detail=True)
            # Each policy evaluated separately, even when multiple signals share a trigger.
            lookup=cand[['symbol','pair_id','close_ms','entry_ms','original_close_ms','original_entry_ms']]
            tr.append(detail.merge(lookup,on=['symbol','pair_id','close_ms','entry_ms'],validate='one_to_one').assign(policy=policy))
            excluded.append(pp.excluded.merge(lookup,on=['symbol','pair_id','close_ms','entry_ms'],validate='one_to_one').assign(policy=policy))
        trade=pd.concat(tr,ignore_index=True) if tr else pd.DataFrame();ex=pd.concat(excluded,ignore_index=True) if excluded else pd.DataFrame()
        for label,df in [('snapshots',sf),('entries',ev),('trades',trade),('exclusions',ex)]:
            q=out/'shards'/f'{sym}_{label}.csv.gz';df.to_csv(q,index=False,compression='gzip');hashes[str(q.relative_to(out))]=sha(q)
        all_trades.append(trade);coverage.append(dict(symbol=sym,cases=len(sf),flow_valid=int(sf.cvv_valid.eq(True).sum()),volume_ref_known=int(sf.cvv_volume_rel20.notna().sum()),corr24_known=int(sf.cvv_corr_volume_delta_24.notna().sum()),triggered=int(ev.status.eq('TRIGGERED').sum()),evaluated=len(trade)))
        print(f'C3 {k}/{len(syms)} {sym} cases={len(sf)}',flush=True)
    metrics=[]
    if all_trades:
        for (pol,side_,period),d in pd.concat(all_trades,ignore_index=True).groupby(['policy','direction','periodo']):
            d=d.reset_index(drop=True);orders=entry_orders(d,[ORDERS[2]]);sim=Executions(d)
            for slots in range(1,11):
                a,_=sim.account(orders[ORDERS[2]],slots,unique_symbol=True)
                metrics.append(dict(policy=pol,direction=side_,periodo=period,slots=slots,mean_all_pct=d.neto_pct.mean(),**a))
    status_counts=pd.concat(counts).groupby(['policy','direction','periodo','status'],as_index=False)['count'].sum() if counts else pd.DataFrame(columns=['policy','direction','periodo','status','count'])
    for name,df in [('coverage.csv',pd.DataFrame(coverage)),('reference_execution.csv',pd.DataFrame(metrics)),('trigger_counts.csv',status_counts)]:
        df.to_csv(out/name,index=False);hashes[name]=sha(out/name)
    hashes['plan.json']=sha(out/'plan.json');atomic_json(out/'summary.json',dict(meta,phase='COMPLETE',file_hashes=hashes,notes=['Reference exits only, exploratory reused November','No full exit matrix or native Reaction/Multi-Swing integration','Independent policy portfolios; closed-equity drawdown; no funding']));(out/'RUNNING').unlink();print('UQ168C3_COMPLETE',flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--symbols',nargs='+');p.add_argument('--side',choices=['BOTH','LONG','SHORT'],default='BOTH');p.add_argument('--cohort',default='ALL');p.add_argument('--wait',type=int,default=15);p.add_argument('--reserve-gib',type=float,default=5);a=p.parse_args();run_batch(a.run,a.out,a.symbols,a.side,a.cohort,a.wait,a.reserve_gib)
if __name__=='__main__':main()

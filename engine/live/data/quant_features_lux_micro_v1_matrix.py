"""BTC one-position research accounting, independent from production. Percent units."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
SMALL_TP=(.25,.5,1.,2.,5.)
SMALL_TE=(5,10,15,20,30,45,60)
FULL_TP=tuple(sorted(set([i/4 for i in range(1,21)]+[i/10 for i in range(1,11)])))
FULL_TE=(1,2,3,5,7,10,15,20,25,30,45,60,90,120,240)
BASE=(.5,.5,30)
COSTS={'base':(4,1),'stress':(4,11)}
CAPITAL=1000.

def save_json(p,x):p.write_text(json.dumps(x,indent=2,allow_nan=False),encoding='utf8')
def path_arrays(b,e,h=240):
    t=b.close_ms.to_numpy();a=b[['open','high','low','close']].to_numpy();i=np.searchsorted(t,e.entry_ms.to_numpy()+v.MIN)
    if len(i) and (i.max()+h>len(a) or not np.array_equal(t[i],e.entry_ms.to_numpy()+v.MIN) or not np.array_equal(t[i+h-1],e.entry_ms.to_numpy()+h*v.MIN)):raise ValueError('Missing execution path')
    return a[i[:,None]+np.arange(h)]

def outcomes(p,d,tp,sl,te):
    p=p[:,:te,:];entry=p[:,0,0];d=np.asarray(d,dtype=float);targ=entry*(1+d*tp/100) if tp else np.full(len(entry),np.nan);stop=entry*(1-d*sl/100) if sl else np.full(len(entry),np.nan)
    o=p[:,:,0];fav=np.where(d[:,None]==1,p[:,:,1],p[:,:,2]);adv=np.where(d[:,None]==1,p[:,:,2],p[:,:,1]);
    tp_open=(o-targ[:,None])*d[:,None]>=0;sl_open=(o-stop[:,None])*d[:,None]<=0
    tp_hit=(fav-targ[:,None])*d[:,None]>=0;sl_hit=(adv-stop[:,None])*d[:,None]<=0
    hit=tp_hit|sl_hit|tp_open|sl_open;first=np.where(hit.any(axis=1),hit.argmax(axis=1),te-1);j=np.arange(len(p));have=hit[j,first];so=sl_open[j,first];to=tp_open[j,first];sh=sl_hit[j,first];th=tp_hit[j,first];amb=have & ~so & ~to & sh & th
    stop_exit=have & (so | (~to & sh));tp_exit=have & ~stop_exit
    price=np.where(stop_exit,np.where(so,o[j,first],stop),np.where(tp_exit,targ,p[j,first,3]));reason=np.where(stop_exit,'SL',np.where(tp_exit,'TP','TE'))
    mask=np.arange(te)[None,:]<first[:,None];f=(fav/entry[:,None]-1)*d[:,None]*100;a=(adv/entry[:,None]-1)*d[:,None]*100;gross=(price/entry-1)*d*100
    mfe=np.maximum(np.maximum(np.where(mask,f,-np.inf).max(axis=1),gross),0);mae=np.minimum(np.minimum(np.where(mask,a,np.inf).min(axis=1),gross),0)
    mfe=np.where(reason=='TE',np.maximum(mfe,f[j,first]),mfe);mae=np.where(reason=='TE',np.minimum(mae,a[j,first]),mae)
    return entry,price,first+1,reason,amb,mfe,mae

def net_pct(entry,price,d,fee,slip):
    d=np.asarray(d);en=entry*(1+d*slip/10000);ex=price*(1-d*slip/10000)
    return 100*(d*(ex-en)-fee/10000*(en+ex))/en

def choose(entry_ms,exit_ms):
    ix=[];busy=-1
    for i in range(len(entry_ms)):
        if entry_ms[i]>=busy:ix.append(i);busy=exit_ms[i]
    return np.asarray(ix,dtype=int)
def metrics(ret,idx,minutes,amb,entry_ms,window_minutes):
    a=ret[idx];eq=np.r_[CAPITAL,CAPITAL*np.cumprod(1+a/100)];dd=(eq/np.maximum.accumulate(eq)-1)*100
    pnl=np.diff(eq);gain=pnl[pnl>0].sum();loss=-pnl[pnl<0].sum()
    return dict(opportunities=len(ret),executed=len(a),omitted=len(ret)-len(a),return_pct=(eq[-1]/CAPITAL-1)*100,book_dd_pct=dd.min(),mean_net_pct=a.mean() if len(a) else np.nan,median_net_pct=np.median(a) if len(a) else np.nan,win_rate_pct=100*(a>0).mean() if len(a) else np.nan,pf_cash=gain/loss if loss else np.nan,exposure_pct=100*minutes[idx].sum()/window_minutes,ambiguous=int(amb[idx].sum()),days_active=len(np.unique(entry_ms[idx]//86400000)))
def ledger(e,idx,ret,price,entry,mins,reason,amb,mfe,mae):
    q=e.copy();q['executed']=False;q.loc[idx,'executed']=True;q['entry_price']=entry;q['exit_price']=price;q['exit_ms']=q.entry_ms+mins*v.MIN;q['exit_min']=mins;q['reason']=reason;q['ambiguous']=amb;q['mfe_observed_pct']=mfe;q['mae_observed_pct']=mae;q['net_pct']=ret;q['equity']=np.nan;q['pnl']=np.nan;q['omission']=np.where(q.executed,'','POSITION_BUSY');eq=np.r_[CAPITAL,CAPITAL*np.cumprod(1+ret[idx]/100)];q.loc[idx,'equity']=eq[1:];q.loc[idx,'pnl']=np.diff(eq);return q

def robustness(q,seed=20261215):
    d=q[q.executed].copy();r=d.net_pct.to_numpy();days=d.entry_ms//86400000
    def comp(a):return (np.prod(1+a/100)-1)*100
    if not len(r):return dict(no_best_trade_pct=np.nan,no_best_day_pct=np.nan,bootstrap_p025=np.nan,bootstrap_p975=np.nan)
    dr=np.array([comp(r[days==k]) for k in np.unique(days)]);best=np.unique(days)[dr.argmax()];rng=np.random.default_rng(seed)
    boot=(np.prod(1+rng.choice(dr,(1000,len(dr)),replace=True)/100,axis=1)-1)*100
    return dict(no_best_trade_pct=comp(np.delete(r,r.argmax())),no_best_day_pct=comp(r[days!=best]),bootstrap_p025=np.quantile(boot,.025),bootstrap_p975=np.quantile(boot,.975))

def run_pilot(a):
    root=Path(a.out);root.mkdir(parents=True,exist_ok=False);start,split,end=map(v.ms,(a.start,a.split,a.end));tf=a.tf
    if not start<split<end or any(x%(tf*v.MIN) for x in (start,split,end)):raise ValueError('Unaligned window')
    grid=FULL_TP if a.full_grid else SMALL_TP;tes=FULL_TE if a.full_grid else SMALL_TE;h=240
    plan=dict(version=v.VERSION,symbol='BTCUSDT',tf=tf,start=v.utc(start),split=v.utc(split),end_exclusive=v.utc(end),classification='DEVELOPMENT_ONLY_AND_CHRONOLOGICAL_CHECK_NOT_BLIND',warmup_min=v.WARM,level_memory_min=v.TTL,tolerance_pct=v.TOL*100,entry_delay_min=1,common_post_min=h,grid_tp_sl=list(grid),te=list(tes),baseline=dict(tp=BASE[0],sl=BASE[1],te=BASE[2]),costs=COSTS,capital=CAPITAL,slots=1,leverage=1,cooldown='no extra; one signal per level episode/rule/direction, one position',flow_status='NOT_EVALUABLE_NO_AGGTRADES',rules=v.RULES,source_files=[],limitations='No funding, spread separately, mark-to-market, liquidation, L2, lots or latency beyond one minute. OHLCV proxies are not observed aggression. 24h memory, partial first pilot.')
    frames=[]
    for p in a.npz:b,m=v.load_npz(p);frames.append(b);plan['source_files'].append(m)
    save_json(root/'plan.json',plan)
    b=v.merge(frames);lo=start-v.WARM*v.MIN;missing=v.gaps(b,lo,end);required=(end-lo)//v.MIN;cov=dict(required=int(required),missing=int(sum((z-y)//v.MIN for y,z in missing)),gaps=[(v.utc(y),v.utc(z)) for y,z in missing],reused=int(required-sum((z-y)//v.MIN for y,z in missing)))
    save_json(root/'coverage.json',cov)
    if missing:raise ValueError('Incomplete required coverage, see coverage.json; no backtest performed')
    b=b[b.close_ms.between(lo+v.MIN,end)].reset_index(drop=True);daily=b.assign(day=pd.to_datetime(b.close_ms-v.MIN,unit='ms',utc=True).dt.strftime('%Y-%m-%d')).groupby('day').size().rename('minutes').reset_index();daily.to_csv(root/'coverage_daily.csv',index=False)
    bt=v.aggregate(b,tf);levels,contacts,e=v.scan(bt,tf,start,end);levels.to_csv(root/'levels.csv.gz',index=False);contacts.to_csv(root/'contacts.csv.gz',index=False);e.to_csv(root/'signals.csv.gz',index=False);bt.to_csv(root/'bars_native.csv.gz',index=False);b.to_csv(root/'bars_1m.csv.gz',index=False)
    if e.empty:raise ValueError('No events; structural outputs saved')
    assert (e.level_first_known_ms<e.decision_ms).all() and (e.decision_ms<e.entry_ms).all()
    e=e.assign(period=np.where(e.signal_ms<=split,'DEV','CHECK'));lim=np.where(e.period=='DEV',split,end);valid=e.entry_ms+h*v.MIN<=lim
    e.assign(evaluable=valid,exclusion=np.where(valid,'','POST_CROSSES_PERIOD_END')).to_csv(root/'signal_audit.csv.gz',index=False);e=e[valid].sort_values(['entry_ms','event_id']).reset_index(drop=True)
    print('STRUCTURE',len(levels),len(contacts),len(e),'evaluable signals',flush=True)
    matrix=[];ledgers=[];rob=[]
    for (rule,direction),all_e in e.groupby(['rule','direction'],sort=True):
        all_e=all_e.reset_index(drop=True);paths=path_arrays(b,all_e,h);direction_vec=all_e.direction.to_numpy();entry_ms=all_e.entry_ms.to_numpy();period=all_e.period.to_numpy()
        for te in tes:
            for tp,sl in [(0.,0.)]+[(x,y) for x in grid for y in grid]:
                en,ex,mins,reason,amb,mfe,mae=outcomes(paths,direction_vec,tp,sl,te);exit_ms=entry_ms+mins*v.MIN
                for period_name,mask,duration in [('DEV',period=='DEV',(split-start)/v.MIN),('CHECK',period=='CHECK',(end-split)/v.MIN),('CONTINUOUS',np.ones(len(all_e),bool),(end-start)/v.MIN)]:
                    loc=np.flatnonzero(mask)
                    if not len(loc):continue
                    ix=choose(entry_ms[loc],exit_ms[loc])
                    for cost,(fee,slip) in COSTS.items():
                        ret=net_pct(en,ex,direction_vec,fee,slip);m=metrics(ret[loc],ix,mins[loc],amb[loc],entry_ms[loc],duration)
                        row=dict(rule=rule,direction=int(direction),period=period_name,cost=cost,tp=tp,sl=sl,te=te,**m);matrix.append(row)
                        if (tp,sl,te)==BASE:
                            q=ledger(all_e.iloc[loc].reset_index(drop=True),ix,ret[loc],ex[loc],en[loc],mins[loc],reason[loc],amb[loc],mfe[loc],mae[loc]);q['cost']=cost;q['simulation_period']=period_name;ledgers.append(q);rob.append(dict(**row,**robustness(q)))
        print('MATRIX',rule,direction,len(all_e),flush=True)
    m=pd.DataFrame(matrix);m.to_csv(root/'matrix.csv.gz',index=False);baseline=pd.DataFrame(rob);baseline.to_csv(root/'baseline_robustness.csv',index=False);pd.concat(ledgers,ignore_index=True).to_csv(root/'baseline_ledger.csv.gz',index=False)
    keys=['rule','direction','tp','sl','te'];dev=m[(m.period=='DEV')&(m.cost=='stress')].copy();check=m[(m.period=='CHECK')&(m.cost=='stress')][keys+['return_pct','executed']].rename(columns={'return_pct':'check_stress_pct','executed':'check_executed'});dev.merge(check,on=keys,how='left').sort_values(['return_pct','executed'],ascending=False).to_csv(root/'ranking_dev_stress.csv.gz',index=False)
    manifest=dict(version=v.VERSION,levels=len(levels),contacts=len(contacts),signal_rule_rows=int(len(valid)),evaluable_rule_rows=len(e),excluded_post=int((~valid).sum()),physical_signal_times=int(e.signal_ms.nunique()),matrix_rows=len(m),configurations=int(m[keys].drop_duplicates().shape[0]),hashes={p.name:v.sha(p) for p in root.iterdir() if p.is_file()},status='PILOT_COMPLETE_NOT_VALIDATED')
    save_json(root/'manifest.json',manifest);print('COMPLETE',manifest['matrix_rows'],flush=True)

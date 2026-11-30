"""Offline V3.5.1 B–D: causal RSI extreme episodes, OHLC barriers, frozen temporal selection.
No exchange calls, no live service writes, no real orders. Percentages are percentage points.
"""
import argparse
import csv
import gzip
import hashlib
import itertools
import json
import math
import shutil
from pathlib import Path
import time

import numpy as np
from engine.live.data.rsi_market_history_v351 import (STEP, FIELDS, SOURCE, load_symbol, file_sha, atomic_json, missing_runs)
from engine.live.data.rsi_market_core import wilder

VERSION='3.5.1-B-E'
THRESHOLDS={'SHORT':(90,92,94,95,96,97,98,99),'LONG':(10,8,6,5,4,3,2,1)}
MODES=('DIRECT','EXIT','SUSTAINED','SECOND')
TPS=(.15,.2,.3,.5,.75,1.,1.1,1.5,2.)
SLS=(.15,.2,.3,.5,.75,1.)
HORIZONS=(1,2,3,5,10,15,30)
COSTS=(.08,.12,.16)
TARGETS=(.1,.2,.3,.5,1.)
MAX_H=30


def read_dataset(path,allow_partial=False):
    path=Path(path); plan=json.loads((path/'plan.json').read_text(encoding='utf-8'))
    if plan['source']!=SOURCE or tuple(plan['fields'])!=FIELDS or plan['period']!=6 or plan['origin_ms']%(1440*STEP):
        raise ValueError('Dataset incompatible con V3.5.1-A')
    if (path/'.fetch.lock').exists(): raise ValueError('Fetch activo o lock residual')
    grids={}; provenance={}; coverage=[]; n=plan['minutes']; start=(plan['start_ms']-plan['origin_ms'])//STEP
    for s in plan['symbols']:
        try: grid,meta=load_symbol(path,plan,s)
        except FileNotFoundError as e: raise ValueError(f'Activo no construido: {s}. Completar fetch primero.') from e
        a=grid[start:start+n]; valid=np.isfinite(a[:,:6]).all(axis=1); rsi=np.isfinite(a[:,6]); complete=bool(valid.all() and rsi.all())
        coverage.append(dict(symbol=s,bars=int(valid.sum()),rsi=int(rsi.sum()),expected=n,complete=complete))
        if not complete and not allow_partial: raise ValueError(f'Cobertura parcial {s}; auditar y reparar o autorizar --allow-partial explícitamente')
        grids[s]=grid; provenance[s]=meta['sha256']
    if (path/'.fetch.lock').exists(): raise ValueError('Dataset cambió durante lectura')
    fingerprint=hashlib.sha256(json.dumps([plan,provenance],sort_keys=True).encode()).hexdigest()
    return plan,grids,provenance,coverage,fingerprint


def split_bounds(plan):
    a=(plan['start_ms']-plan['origin_ms'])//STEP; b=a+plan['minutes']; n=b-a
    return {'explore':(a,a+n//2),'validation':(a+n//2,a+3*n//4),'test':(a+3*n//4,b)}


def signals(rsi,side,threshold,mode,sustain=3,second_window=30):
    """Indices of signal candle; no future. Unknown starts never count as direct/second.
    EXIT/SUSTAINED also require observed episode start. Missing RSI resets all state.
    """
    rsi=np.asarray(rsi); valid=np.isfinite(rsi)
    ext=valid & ((rsi>=threshold) if side=='SHORT' else (rsi<=threshold))
    edges=np.flatnonzero(np.diff(np.r_[False,ext,False])); result=[]; previous_exit=None
    for a,b in zip(edges[::2],edges[1::2]):
        known=a>0 and valid[a-1] and not ext[a-1]
        if not known: previous_exit=None; continue
        if mode=='DIRECT': result.append(a)
        elif mode=='SUSTAINED' and b-a>=sustain: result.append(a+sustain-1)
        elif mode=='EXIT' and b<len(rsi) and valid[b]: result.append(b)
        elif mode=='SECOND' and previous_exit is not None and 0<a-previous_exit<=second_window and valid[previous_exit:a].all(): result.append(a)
        previous_exit=b if b<len(rsi) and valid[b] else None
    return np.asarray(result,dtype=np.int64)


def group_key(side,threshold,mode): return f'{side}_{threshold}_{mode}'


class Group:
    """Chronologically sorted signals and 30 subsequent OHLC candles. First open is entry."""
    def __init__(self,grids,side,threshold,mode,bounds,delay=0):
        self.side=side;self.threshold=threshold;self.mode=mode; self.key=group_key(side,threshold,mode)
        symbols=[]; indices=[]; paths=[]; signal_values=[]; self.grids=grids
        a,b=bounds
        for sym,g in sorted(grids.items()):
            sig=signals(g[:b,6],side,threshold,mode)
            # Shared eligibility: all 30 minutes fit in the partition; not requiring valid future prices.
            sig=sig[(sig>=a)&(sig+1+delay+MAX_H<=b)]
            if not len(sig):continue
            symbols.extend([sym]*len(sig));indices.extend(sig); signal_values.extend(g[sig,6]);
            paths.append(g[sig[:,None]+1+delay+np.arange(MAX_H)[None,:],:4])
        self.symbol=np.asarray(symbols,dtype=str); self.signal=np.asarray(indices,dtype=np.int64);self.entry=self.signal+1+delay
        self.rsi=np.asarray(signal_values,dtype=float)
        self.path=np.concatenate(paths) if paths else np.empty((0,MAX_H,4))
        order=np.lexsort((self.symbol,self.entry));self.symbol=self.symbol[order];self.signal=self.signal[order];self.entry=self.entry[order];self.rsi=self.rsi[order];self.path=self.path[order]
        self.n=len(order); self.valid=np.isfinite(self.path).all(axis=2)&(self.path>0).all(axis=2)
        self.first_gap=first_true(~self.valid);self.p=self.path[:,0,0]; sign=1 if side=='LONG' else -1
        with np.errstate(divide='ignore',invalid='ignore'):
            self.open_ret=sign*(self.path[:,:,0]/self.p[:,None]-1)*100
            self.close_ret=sign*(self.path[:,:,3]/self.p[:,None]-1)*100
            self.fav=sign*(self.path[:,:,1 if sign==1 else 2]/self.p[:,None]-1)*100
            self.adv=sign*(self.path[:,:,2 if sign==1 else 1]/self.p[:,None]-1)*100
        self.hits={};self.stops={}
    def barriers(self,tp,sl):
        # Both levels on the same bar: stop wins, except a known opening gap crossing TP alone.
        if tp not in self.hits:self.hits[tp]=first_true(self.fav>=tp-1e-10)
        if sl not in self.stops:self.stops[sl]=first_true(self.adv<=-sl+1e-10)
        return self.hits[tp],self.stops[sl]
    def ambiguous(self,tp,sl,h):
        hit,stop=self.barriers(tp,sl); end=np.minimum(hit,h-1); opening=self.open_ret[np.arange(self.n),end]
        return (hit==stop)&(hit<h)&(self.first_gap>hit)&(opening<tp-1e-10)&(opening>-sl+1e-10)
    def outcomes(self,tp,sl,h):
        hit,stop=self.barriers(tp,sl); idx=np.arange(self.n)
        end=np.minimum(np.minimum(hit,stop),h-1);gap=self.first_gap<=end
        # Missing entry = no fill; missing after entry = unresolved open position.
        reason=np.full(self.n,'TIME',dtype='<U12');reason[(hit<=stop)&(hit<h)]='TP';reason[(stop<=hit)&(stop<h)]='SL'
        opening=self.open_ret[idx,end]
        # Opening price is known to precede the high and low of that bar.
        reason[(reason=='SL')&(opening>=tp-1e-10)]='TP'
        raw=np.where(reason=='TP',tp,np.where(reason=='SL',np.minimum(-sl,opening),self.close_ret[idx,end]))
        reason[gap]='GAP';reason[self.first_gap==0]='NO_ENTRY';raw[gap]=np.nan
        return raw,reason,end


def first_true(mask):
    return np.where(mask.any(axis=1),mask.argmax(axis=1),mask.shape[1])


def stats(raw,reason,cost):
    net=raw[np.isfinite(raw)]-cost; n=len(net); pos=net[net>0];neg=net[net<0]
    return dict(signals=len(raw),resolved=n,unresolved=int((reason=='GAP').sum()),no_entry=int((reason=='NO_ENTRY').sum()),
        coverage=n/len(raw) if len(raw) else 0.,mean_net=float(net.mean()) if n else None,
        win_pct=float((net>0).mean()*100) if n else None,pf=float(pos.sum()/-neg.sum()) if len(neg) else None,
        median_net=float(np.median(net)) if n else None)


def params(g,tp,sl,h,cost):
    return dict(side=g.side,threshold=g.threshold,mode=g.mode,tp=tp,sl=sl,horizon=h,cost=cost)


def research(g,origin):
    """Opportunity reactions from next open, valid complete horizons only. PRE features use signal close."""
    for h in HORIZONS:
        complete=g.first_gap>=h; n=int(complete.sum())
        fav=np.maximum(0,g.fav[complete,:h].max(axis=1)); adv=np.maximum(0,-g.adv[complete,:h].min(axis=1))
        yield dict(side=g.side,threshold=g.threshold,mode=g.mode,horizon=h,signals=g.n,complete=n,
          mean_return=float(g.close_ret[complete,h-1].mean()) if n else None,mean_mfe=float(fav.mean()) if n else None,
          mean_mae=float(adv.mean()) if n else None,**{f'hit_{t:g}_pct':float((fav>=t).mean()*100) if n else None for t in TARGETS})


def context_arrays(grids):
    """Closed higher-TF RSI, sampled at each 1m signal close; no forward fill over incomplete higher bars."""
    result={}
    for sym,x in grids.items():
        d={}
        for tf in (5,15,30,60):
            count=len(x)//tf; blocks=x[:count*tf,3].reshape(count,tf)
            close=np.where(np.isfinite(blocks).all(axis=1),blocks[:,-1],np.nan); r=np.full(count,np.nan)
            for a,b in missing_runs(np.isfinite(close)):
                if b-a>=30:r[a+29:b]=wilder(close[a:b].tolist(),6)[29:]
            d[tf]=r
        result[sym]=d
    return result


def episode_rows(g,origin,contexts=None):
    """Exploration only. One row per group/episode; groups can overlap."""
    for k,(s,i,e) in enumerate(zip(g.symbol,g.signal,g.entry)):
        x=g.grids[s]; i=int(i); row=dict(symbol=s,side=g.side,threshold=g.threshold,mode=g.mode,signal_close_ms=origin+(i+1)*STEP,entry_open_ms=origin+int(e)*STEP,rsi=float(g.rsi[k]))
        for h in (5,15,30):
            v=x[max(0,i-h):i+1,3]; row[f'pre_return_{h}']=float((v[-1]/v[0]-1)*100) if len(v)==h+1 and np.isfinite(v).all() else None
        v=x[max(0,i-20):i,5]; row['relative_volume_20']=float(x[i,5]/v.mean()) if len(v)==20 and np.isfinite(v).all() and v.mean()>0 else None
        v=x[max(0,i-14):i+1,:4]; row['tr14_pct']=float(np.maximum.reduce([v[1:,1]-v[1:,2],abs(v[1:,1]-v[:-1,3]),abs(v[1:,2]-v[:-1,3])]).mean()/v[-1,3]*100) if len(v)==15 and np.isfinite(v).all() else None
        # Other useful PRE context; never look after signal.
        btc=g.grids.get('BTCUSDT');row['btc_rsi6']=float(btc[i,6]) if btc is not None and np.isfinite(btc[i,6]) else None
        for tf in (5,15,30,60):
            j=(i+1)//tf-1; a=contexts[s][tf] if contexts is not None else []
            row[f'rsi6_{tf}m']=float(a[j]) if 0<=j<len(a) and np.isfinite(a[j]) else None
        # Consecutive directional candles ending at the signal, capped at 30.
        for direction,sign in [('up',1),('down',-1)]:
            streak=0
            for j in range(i,max(-1,i-30),-1):
                if not np.isfinite(x[j,:4]).all() or sign*(x[j,3]-x[j,0])<=0:break
                streak+=1
            row[f'pre_streak_{direction}']=streak
        ext=x[max(0,i-29):i+1,6];mask=np.isfinite(ext)&(ext>=g.threshold if g.side=='SHORT' else ext<=g.threshold);non=np.flatnonzero(~mask)
        row['extreme_streak_at_signal']=int(len(mask)-1-non[-1]) if len(non) else len(mask)
        w=x[max(0,i-29):i+1,:4];ok=len(w)==30 and np.isfinite(w).all()
        row['distance_high30_pct']=float((w[:,1].max()/w[-1,3]-1)*100) if ok else None
        row['distance_low30_pct']=float((1-w[:,2].min()/w[-1,3])*100) if ok else None
        for h in HORIZONS:
            ok=g.first_gap[k]>=h
            row[f'return_{h}']=float(g.close_ret[k,h-1]) if ok else None
            row[f'mfe_{h}']=float(max(0,g.fav[k,:h].max())) if ok else None
            row[f'mae_{h}']=float(max(0,-g.adv[k,:h].min())) if ok else None
            for t in TARGETS:
                hit=np.flatnonzero(g.fav[k,:h]>=t) if ok else []
                row[f'hit_{t:g}_at_{h}']=int(hit[0]+1) if len(hit) else None
        yield row


def portfolio(groups,configs,origin,capital=1000.):
    """Single slot, alphabetical ties (then side). No looking at outcome to choose.
    Skip entries whose first bar is absent, halt at unknown open trade. No same-minute reuse.
    """
    all_rows=[]
    for g,c in zip(groups,configs):
        raw,reason,end=g.outcomes(c['tp'],c['sl'],c['horizon']);amb=g.ambiguous(c['tp'],c['sl'],c['horizon'])
        all_rows.extend((int(e),str(s),g.side,k,g,c,raw[k],str(reason[k]),int(end[k]),bool(amb[k])) for k,(e,s) in enumerate(zip(g.entry,g.symbol)))
    all_rows.sort(key=lambda v:(v[0],v[1],v[2])); equity=float(capital);peak=equity;dd=0.;next_entry=-1; skipped=0;missing=0;trades=[];halt=None
    for j,(e,s,side,k,g,c,raw,reason,end,ambiguous) in enumerate(all_rows):
        if e<next_entry:skipped+=1;continue
        if reason=='NO_ENTRY':missing+=1;continue
        if reason=='GAP':
            halt=dict(symbol=s,entry_open_ms=origin+e*STEP,gap_open_ms=origin+(e+int(g.first_gap[k]))*STEP,remaining=len(all_rows)-j-1);break
        net=float(raw)-c['cost'];before=equity;equity=max(0.,equity*(1+net/100));peak=max(peak,equity);dd=max(dd,(1-equity/peak)*100)
        # Exit may be intra-bar; next open after exit bar is earliest possible reuse.
        next_entry=e+end+1
        trades.append(dict(symbol=s,side=side,threshold=c['threshold'],mode=c['mode'],signal_close_ms=origin+(int(g.signal[k])+1)*STEP,entry_open_ms=origin+e*STEP,exit_bar_open_ms=origin+(e+end)*STEP,exit_known_ms=origin+next_entry*STEP,entry_price=float(g.p[k]),exit_price=float(g.p[k]*(1+(1 if side=='LONG' else -1)*float(raw)/100)),rsi=float(g.rsi[k]),tp=c['tp'],sl=c['sl'],horizon=c['horizon'],cost=c['cost'],reason=reason,ambiguous_intrabar=ambiguous,raw_pct=float(raw),net_pct=net,capital_before=before,capital_after=equity,drawdown_pct=(1-equity/peak)*100))
        if equity<=0:
            halt=dict(symbol=s,reason='INSOLVENT',entry_open_ms=origin+e*STEP,remaining=len(all_rows)-j-1);break
    wins=[t for t in trades if t['net_pct']>0];loss=[t for t in trades if t['net_pct']<0];gain=sum(t['capital_after']-t['capital_before'] for t in wins);loss_usd=sum(t['capital_before']-t['capital_after'] for t in loss)
    daily={};by_symbol={}
    for t in trades:
        day=(t['exit_known_ms']-1)//(1440*STEP);daily[day]=daily.get(day,0)+t['capital_after']-t['capital_before']
        by_symbol[t['symbol']]=by_symbol.get(t['symbol'],0)+t['capital_after']-t['capital_before']
    nets=[t['net_pct'] for t in trades]; without_best=None
    if nets:
        remaining=list(nets);remaining.remove(max(remaining));without_best=(math.prod(max(0,1+v/100) for v in remaining)-1)*100
    return dict(signals=len(all_rows),trades=len(trades),wins=len(wins),skipped_slot=skipped,no_entry=missing,halt=halt,capital_final=equity,return_pct=(equity/capital-1)*100,max_drawdown_pct=dd,profit_factor=gain/loss_usd if loss_usd else None,mean_net=float(np.mean(nets)) if nets else None,median_net=float(np.median(nets)) if nets else None,ambiguous_trades=sum(t['ambiguous_intrabar'] for t in trades),days_with_trades=len(daily),positive_days=sum(v>0 for v in daily.values()),best_symbol=max(by_symbol,key=by_symbol.get) if by_symbol else None,best_symbol_pnl=max(by_symbol.values()) if by_symbol else None,return_without_best_trade_pct=without_best),trades


def write_csv(path,rows):
    opener=gzip.open if str(path).endswith('.gz') else open
    with opener(path,'wt',encoding='utf-8',newline='') as f:
        it=iter(rows);first=next(it,None)
        if first is None:return
        w=csv.DictWriter(f,fieldnames=list(first));w.writeheader();w.writerow(first);w.writerows(it)


def ranked(row,min_trades):
    return row['resolved']>=min_trades and row['coverage']>=.99 and row['mean_net'] is not None and row['mean_net']>0


def run(dataset,out,allow_partial=False,profile='full',delay=0,top=12,min_trades=30,capital=1000.):
    if not 0<=delay<=2 or not 1<=top<=30 or min_trades<1 or not math.isfinite(capital) or capital<=0: raise ValueError('Parámetros de ejecución inválidos')
    dataset=Path(dataset).resolve();out=Path(out).resolve()
    if out==dataset or out.exists():raise ValueError('La carpeta de resultados debe ser nueva, distinta del dataset')
    if profile not in ('full','pilot'):raise ValueError('Perfil inválido')
    parent=out.parent
    while not parent.exists():parent=parent.parent
    if shutil.disk_usage(parent).free<2*2**30:raise ValueError('Menos de 2 GiB libres para resultados; usar otro disco')
    plan,grids,provenance,cov,fingerprint=read_dataset(dataset,allow_partial)
    bounds=split_bounds(plan);origin=plan['origin_ms'];out.mkdir(parents=True)
    config=dict(version=VERSION,dataset=str(dataset),dataset_fingerprint=fingerprint,plan_sha256=file_sha(dataset/'plan.json'),symbols_sha256=provenance,coverage=cov,bounds={s:[origin+a*STEP,origin+b*STEP] for s,(a,b) in bounds.items()},delay_bars=delay,profile=profile,top_per_side=top,min_trades=min_trades,capital_initial=capital,allow_partial=allow_partial,code_sha256=file_sha(Path(__file__)))
    atomic_json(out/'run.json',dict(config,phase='RUNNING'))
    tps,sls,hs,costs=(TPS,SLS,HORIZONS,COSTS) if profile=='full' else ((.3,1.1),(.3,.5),(3,5,30),(.12,))
    config['grid']=dict(tp=list(tps),sl=list(sls),horizon=list(hs),cost=list(costs),thresholds=THRESHOLDS,modes=MODES)
    matrix=[];summary=[];contexts=context_arrays(grids)
    # One group in memory at a time; write episode rows as an iterator.
    def rows():
        for side,thresholds in THRESHOLDS.items():
            for threshold,mode in itertools.product(thresholds,MODES):
                g=Group(grids,side,threshold,mode,bounds['explore'],delay)
                print(f'explore {g.key}: {g.n} señales',flush=True)
                summary.extend(research(g,origin))
                if shutil.disk_usage(out).free<2*2**30:raise ValueError('Espacio libre insuficiente durante investigación')
                for tp,sl,h in itertools.product(tps,sls,hs):
                    raw,reason,_=g.outcomes(tp,sl,h);ambiguous=int(g.ambiguous(tp,sl,h).sum())
                    for cost in costs: matrix.append(dict(params(g,tp,sl,h,cost),ambiguous=ambiguous,**stats(raw,reason,cost)))
                yield from episode_rows(g,origin,contexts)
    write_csv(out/'episodes_explore.csv.gz',rows());write_csv(out/'reaction_explore.csv',summary);write_csv(out/'matrix_explore.csv',matrix)
    # Rank by base cost only (0.12%), retain sensitivity in full matrix.
    keys=('side','threshold','mode','tp','sl','horizon','cost')
    selected=[]
    for side in THRESHOLDS:
        pool=[r for r in matrix if r['side']==side and abs(r['cost']-.12)<1e-9 and ranked(r,min_trades)]
        pool.sort(key=lambda r:(-r['mean_net'],-r['resolved'],r['threshold'],r['mode'],r['tp'],r['sl'],r['horizon']))
        selected.extend([[{k:r[k] for k in keys}] for r in pool[:top]])
    # Build selected groups on demand to bound RAM; evaluate singles then 3x3 pair candidates.
    def evaluate(spec,split):
        gs=[Group(grids,c['side'],c['threshold'],c['mode'],bounds[split],delay) for c in spec]
        return portfolio(gs,spec,origin,capital)
    def eligible(m):return m['halt'] is None and m['trades']>=min_trades and m['return_pct']>0
    candidates=[]; exploration=[]
    for spec in selected:
        m,_=evaluate(spec,'explore');candidates.append(spec);exploration.append(m)
    best={}
    for side in THRESHOLDS:
        best[side]=sorted([i for i,s in enumerate(candidates) if s[0]['side']==side and eligible(exploration[i])],key=lambda i:-exploration[i]['return_pct'])[:3]
    for i,j in itertools.product(best['SHORT'],best['LONG']):
        spec=candidates[i]+candidates[j];m,_=evaluate(spec,'explore');candidates.append(spec);exploration.append(m)
    # Freeze validation candidate list before reading validation outcomes.
    frozen=[dict(id=f'C{i+1:03}',configs=spec,explore=m) for i,(spec,m) in enumerate(zip(candidates,exploration)) if eligible(m)]
    atomic_json(out/'candidates_frozen.json',frozen)
    evaluated=[]
    for c in frozen:
        m,tr=evaluate(c['configs'],'validation');evaluated.append(dict(c,validation=m));write_csv(out/f"{c['id']}_validation_trades.csv",tr)
    viable=[c for c in evaluated if eligible(c['validation'])];viable.sort(key=lambda c:(-c['validation']['return_pct'],c['id']))
    winner=viable[0] if viable else None
    atomic_json(out/'selection_frozen.json',dict(rule='positive explore and validation, min closed trades, no unresolved position; max validation return',winner=winner,candidates=evaluated))
    final=None
    if winner:
        final,tr=evaluate(winner['configs'],'test');write_csv(out/'test_trades.csv',tr)
        # sensitivity on frozen test winner, no reranking.
        sensitivity=[]
        for cost in COSTS:
            spec=[dict(c,cost=cost) for c in winner['configs']];m,_=evaluate(spec,'test');sensitivity.append(dict(cost=cost,**m))
        atomic_json(out/'test_sensitivity.json',sensitivity)
    atomic_json(out/'run.json',dict(config,phase='COMPLETE',matrix_rows=len(matrix),validation_candidates=len(evaluated),winner_id=winner['id'] if winner else None,test=final,output_hashes={p.name:file_sha(p) for p in out.iterdir() if p.is_file() and p.name!='run.json'}))
    return dict(matrix_rows=len(matrix),validation_candidates=len(evaluated),winner_id=winner['id'] if winner else None,test=final)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--dataset',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--allow-partial',action='store_true');p.add_argument('--profile',choices=('full','pilot'),default='full');p.add_argument('--delay-bars',type=int,default=0);p.add_argument('--top',type=int,default=12);p.add_argument('--min-trades',type=int,default=30);p.add_argument('--capital',type=float,default=1000.)
    a=p.parse_args(argv);print(json.dumps(run(a.dataset,a.out,a.allow_partial,a.profile,a.delay_bars,a.top,a.min_trades,a.capital),indent=2))

if __name__=='__main__':main()

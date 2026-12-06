"""Offline V351 adapter and bounded-memory study runner. No production writes."""
import argparse,hashlib,json,shutil
from importlib import import_module
from pathlib import Path
from collections import defaultdict
from dataclasses import asdict
from array import array
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from engine.live.data.rsi_market_history_v351 import load_symbol,FIELDS,SOURCE,file_sha
from engine.live.data.rsi_pump_divergence_v2 import aggregate,scan,Rules,valid_ohlcv,STEP
from engine.live.data.rsi_dump_divergence_v23 import scan_long
from engine.live.data.quant_features_v1 import Config,Features,METHODS,VARIANTS,HORIZONS,STAGES,VERSION,select_pairs
DAY=1440*STEP

def validate_plan(dataset,symbols,tfs):
    p=json.loads((dataset/'plan.json').read_text());s=sorted(symbols or p['symbols'])
    if p['source']!=SOURCE or tuple(p['fields'])!=FIELDS or p['period']!=6 or not s or len(s)!=len(set(s)) or not set(s)<=set(p['symbols']) or (dataset/'.fetch.lock').exists():raise ValueError('invalid V351 dataset/selection')
    if not tfs or len(tfs)!=len(set(tfs)) or not set(tfs)<=set((1,3,5,15)):raise ValueError('V1 only supports 1,3,5,15m crypto')
    if p['end_ms']-p['start_ms']<6*DAY:raise ValueError('at least 6 complete days required')
    return p,s

def split_bounds(p):
    d=(p['end_ms']-p['start_ms'])//DAY
    return p['start_ms']+d//3*DAY,p['start_ms']+2*d//3*DAY

class Post:
    def __init__(self,grid,origin,end,delay=1):
        self.grid=grid;self.origin=origin;self.end=end;self.delay=delay
        self.bad=np.r_[0,np.cumsum(~valid_ohlcv(grid))]
        self.cache={}
    def attach(self,e):
        if e.empty:return e.copy()
        e=e.copy();t=e.close_ms.to_numpy(dtype=np.int64);i=(t-self.origin)//STEP+self.delay
        if np.any((t-self.origin)%STEP):raise ValueError('timestamp alignment')
        e['entry_ms']=self.origin+i*STEP
        sign=np.where(e.direction.eq('LONG'),1.,-1.)
        for h in HORIZONS:
            if h not in self.cache:
                b=self.grid
                self.cache[h]=(sliding_window_view(b[:,1],h).max(axis=1),sliding_window_view(b[:,2],h).min(axis=1)) if len(b)>=h else (np.array([]),np.array([]))
            high,low=self.cache[h];v=(i>=0)&(i+h<=len(self.grid))&(e.entry_ms.to_numpy()+h*STEP<=self.end);j=np.flatnonzero(v);v[j]&=(self.bad[i[j]+h]==self.bad[i[j]])
            j=np.flatnonzero(v);k=i[j];p=self.grid[k,0];sg=sign[j];m=np.full(len(e),np.nan);a=m.copy();r=m.copy()
            m[j]=np.maximum(0,100*np.where(sg>0,high[k]/p-1,1-low[k]/p));a[j]=np.maximum(0,100*np.where(sg>0,1-low[k]/p,high[k]/p-1));r[j]=100*sg*(self.grid[k+h-1,3]/p-1)
            e[f'mfe_{h}']=m;e[f'mae_{h}']=a;e[f'return_{h}']=r
            if 'base_atr' in e:
                atr=e.base_atr.to_numpy(float)[j];scale=np.full(len(e),np.nan);tmp=np.full(len(j),np.nan);np.divide(p,100*atr,out=tmp,where=np.isfinite(atr)&(atr>0));scale[j]=tmp
                e[f'mfe_atr_{h}']=m*scale;e[f'mae_atr_{h}']=a*scale;e[f'return_atr_{h}']=r*scale
        return e

class Stats:
    def __init__(self):self.n=0;self.symbols=set();self.days=set();self.values=[array('d') for _ in range(6)];self.spool=None
    def spill(self,path):
        if not any(len(x) for x in self.values):return
        self.spool=path
        for i,x in enumerate(self.values):
            if len(x):
                with Path(str(path)+f'.{i}').open('ab') as f:x.tofile(f)
                self.values[i]=array('d')
    def bytes(self):return sum(len(x)*x.itemsize for x in self.values)
    def load_values(self):
        for i,x in enumerate(self.values):
            p=Path(str(self.spool)+f'.{i}') if self.spool is not None else None
            if p is not None and p.exists():yield np.concatenate([np.fromfile(p,dtype=np.float64),np.asarray(x)])
            else:yield np.asarray(x)
    def add(self,e,h,symbol,limit):
        self.n+=len(e);mask=np.isfinite(e[f'mfe_{h}'].to_numpy(float)) & (e.entry_ms.to_numpy()+h*STEP<=limit)
        if not mask.any():return
        self.symbols.add(symbol);self.days.update(np.unique(e.close_ms.to_numpy()[mask]//DAY).tolist())
        for dst,key in zip(self.values,(f'mfe_{h}',f'mae_{h}',f'return_{h}',f'mfe_atr_{h}',f'mae_atr_{h}',f'return_atr_{h}')):
            if key in e:dst.extend(e[key].to_numpy(float)[mask])
    def result(self):
        m,a,r,ma,aa,ra=self.load_values();n=len(m)
        def med(x):return float(np.nanmedian(x)) if np.isfinite(x).any() else None
        return dict(selected=self.n,evaluable=n,censored=self.n-n,symbols=len(self.symbols),days=len(self.days),mfe_med=med(m),mae_med=med(a),return_mean=float(r.mean()) if n else None,return_med=med(r),mfe_atr_med=med(ma),mae_atr_med=med(aa),return_atr_med=med(ra),target_05_pct=float(100*(m>=.5).mean()) if n else None,balanced_05_pct=float(100*((m>=.5)&(a<=.5)).mean()) if n else None,atr_evaluable=int((np.isfinite(ma)&np.isfinite(aa)).sum()),target_1atr_pct=float(100*(ma[np.isfinite(ma)&np.isfinite(aa)]>=1).mean()) if (np.isfinite(ma)&np.isfinite(aa)).any() else None,balanced_1atr_pct=float(100*((ma[np.isfinite(ma)&np.isfinite(aa)]>=1)&(aa[np.isfinite(ma)&np.isfinite(aa)]<=1)).mean()) if (np.isfinite(ma)&np.isfinite(aa)).any() else None)

class Matrix:
    def __init__(self,cal,split,end,spool=None,buffer_mib=128):self.cal=cal;self.split=split;self.end=end;self.stats=defaultdict(Stats);self.spool=spool;self.buffer_mib=buffer_mib;self.spills=0
    def maybe_spill(self):
        if self.spool is None or sum(s.bytes() for s in self.stats.values())<=self.buffer_mib*1024**2:return
        self.spool.mkdir(exist_ok=True)
        for i,s in enumerate(self.stats.values()):s.spill(self.spool/str(i))
        self.spills+=1
    def add(self,e,symbol,kind,method,threshold,variant):
        if e.empty:return
        for (direction,tf,stage),g in e.groupby(['direction','tf','stage']):
            for h in HORIZONS:
                for label,lo,hi in [('dev',self.cal,self.split),('check',self.split,self.end)]:
                    k=(kind,direction,tf,stage,method,threshold,variant,h,label)
                    self.stats[k].add(g[(g.close_ms>lo)&(g.close_ms<=hi)],h,symbol,hi)
    def frame(self):
        rows={}
        keys=['kind','direction','tf','stage','method','threshold','variant','horizon_min']
        for k,s in self.stats.items():
            row=rows.setdefault(k[:-1],dict(zip(keys,k[:-1])));row.update({k[-1]+'_'+n:v for n,v in s.result().items()})
        f=pd.DataFrame(rows.values());
        if len(f):f['dev_rank_eligible']=(f.dev_evaluable>=50)&(f.dev_symbols>=10);f['check_sample_ok']=(f.check_evaluable>=20)&(f.check_symbols>=5)
        return f

REFS=(('P02','SHORT',1,'FORMATION',10,95,5,.5,2,20),('P02-L','LONG',1,'FORMATION',10,95,5,.5,2,20),('L01','LONG',5,'CONFIRM_1',5,90,10,.5,3,15),('L02','LONG',5,'CONFIRM_1',5,90,5,1,3,15),('P01','SHORT',3,'CONFIRM_1',5,85,5,.1,2,20))
def references(b,t,tf,start,end,direction):
    # Reuse V2.2-L detector's original broad population before profile filtering.
    detect=scan if direction=='SHORT' else scan_long
    raw=pd.DataFrame(detect(b,t,tf,Rules()))
    if raw.empty:return raw
    raw=raw[(raw.close_ms>start)&(raw.close_ms<=end)].copy();raw['direction']=direction
    raw['anchor_ms']=raw.h1_ms
    rr=raw.h1_rsi if direction=='SHORT' else 100-raw.h1_rsi
    parts=[]
    for name,side,rtf,stage,p,r,d,h,g1,g2 in REFS:
        if (side,rtf)!=(direction,tf):continue
        mask=(raw.stage==stage)&(raw.pump_pct>=p)&(rr>=r)&(raw.delta_rsi>=d)&(raw.extension_pct>=h)&raw.gap_bars.between(g1,g2)
        x=raw[mask].sort_values(['close_ms','h2_ms']).drop_duplicates('h1_ms').copy();x['profile']=name;parts.append(x)
    return pd.concat(parts,ignore_index=True) if parts else pd.DataFrame()

def write_frame(path,parts):
    f=pd.concat([x for x in parts if len(x)],ignore_index=True) if any(len(x) for x in parts) else pd.DataFrame(columns=['symbol','direction','tf','stage','close_ms'])
    f.to_csv(path,index=False,compression='gzip');return len(f)

def run(dataset,out,symbols=None,tfs=(1,3,5,15),cfg=Config(),delay=1,plan_only=False):
    dataset=Path(dataset).resolve();out=Path(out).resolve();p,syms=validate_plan(dataset,symbols,tfs);cal,split=split_bounds(p);end=p['end_ms'];start=p['start_ms']
    if delay not in (0,1):raise ValueError('delay')
    if out==dataset or dataset in out.parents:raise ValueError('output must be outside source dataset')
    plan=dict(version=VERSION,mode='OFFLINE_EXPLORATORY_NO_FILLS',dataset=str(dataset),symbols=syms,tfs=list(tfs),start_ms=start,calibration_end_ms=cal,development_end_ms=split,end_ms=end,delay_bars=delay,config=asdict(cfg),methods=METHODS,variants=VARIANTS,horizons=HORIZONS,reference_profiles=REFS,calibration='fixed first third; percentiles/MAD matched by symbol/tf/direction/gap; no rolling refit',scope='crypto 24/7 only; no tick size or exchange session adapter',selection='first qualifying FORMATION per H1 within evaluation, before later stages/outcomes',rank='development only; check reused November exploratory')
    if plan_only:print(json.dumps(plan,indent=2));return plan
    out.mkdir(parents=True,exist_ok=False)
    for sub in ('events','impulses','references'):(out/sub).mkdir()
    (out/'plan.json').write_text(json.dumps(plan,indent=2));(out/'RUNNING').touch();matrix=Matrix(cal,split,end,out/'.matrix_spool');refstats=defaultdict(Stats);hashes={};coverage=[];calibration=[]
    for num,s in enumerate(syms,1):
        if shutil.disk_usage(out).free<2*1024**3:raise RuntimeError("Less than 2 GiB free; run stopped safely, keep partial output for audit")
        grid,meta=load_symbol(dataset,p,s);hashes[s]=meta['sha256']
        if meta['status']!='COMPLETE':raise ValueError('partial data '+s)
        post=Post(grid,p['origin_ms'],end,delay);evs=[];imps=[];refs=[]
        for tf in sorted(tfs):
            b,t=aggregate(grid,p['origin_ms'],tf);f=Features(b,t,tf,start,cal,cfg)
            for direction in ('SHORT','LONG'):
                e=f.pairs(direction,cal,end);im=f.impulses(direction,cal,end);ref=references(b,t,tf,start,end,direction)
                for part in (e,im,ref):part['symbol']=s
                e=post.attach(e);im=post.attach(im);ref=post.attach(ref)
                evs.append(e);imps.append(im);refs.append(ref)
                for method,(_,thresholds) in METHODS.items():
                    for threshold in thresholds:
                        if len(im):matrix.add(im[(im.method==method)&(im.threshold==threshold)],s,'IMPULSE',method,threshold,'BASE')
                        for variant in VARIANTS:matrix.add(select_pairs(e,method,threshold,variant),s,'DIVERGENCE',method,threshold,variant)
                if len(ref):
                    for name,g in ref.groupby('profile'):
                        matrix.add(g,s,'LEGACY',name,0,'ORIGINAL')
                        for h in HORIZONS:refstats[(name,h)].add(g,h,s,end)
                coverage.append(dict(symbol=s,tf=tf,direction=direction,bars=len(b),valid_bars=int(f.ok.sum()),calibration_bars=int(f.cal.sum()),formation_pairs=int(e.stage.eq('FORMATION').sum()) if len(e) else 0,impulse_crossings=len(im),reference_events=len(ref)))
            calibration.extend(dict(symbol=s,**x) for x in f.calibration_rows.values())
        matrix.maybe_spill()
        counts=[write_frame(out/sub/(s+'.csv.gz'),parts) for sub,parts in [('events',evs),('impulses',imps),('references',refs)]]
        if num%10==0 or num==len(syms):print(f'UQ_V1 {num}/{len(syms)} {s} stage_rows={counts[0]} impulses={counts[1]} refs={counts[2]}',flush=True)
    if (dataset/'.fetch.lock').exists() or json.loads((dataset/'plan.json').read_text())!=p:raise ValueError('source changed')
    f=matrix.frame();f.to_csv(out/'matrix.csv',index=False)
    if matrix.spool.exists():shutil.rmtree(matrix.spool)
    if len(f):
        eligible=f[f.dev_rank_eligible].copy();rank=eligible.sort_values(['dev_return_mean','dev_evaluable'],ascending=False).groupby(['kind','direction','tf','stage','horizon_min'],sort=False).head(10);rank.to_csv(out/'top_return.csv',index=False)
        eligible.sort_values(['dev_balanced_05_pct','dev_evaluable'],ascending=False).groupby(['kind','direction','tf','stage','horizon_min'],sort=False).head(10).to_csv(out/'top_balanced.csv',index=False)
    else:
        f.to_csv(out/'top_return.csv',index=False);f.to_csv(out/'top_balanced.csv',index=False)
    pd.DataFrame([dict(profile=k[0],horizon_min=k[1],**v.result()) for k,v in sorted(refstats.items())]).to_csv(out/'legacy_full.csv',index=False)
    pd.DataFrame(coverage).to_csv(out/'coverage.csv',index=False)
    pd.DataFrame(calibration).to_csv(out/'calibration.csv',index=False)
    modules=['quant_features_v1','quant_features_audit_v1','rsi_market_history_v351','rsi_pump_divergence_v2','rsi_dump_divergence_v23','rsi_market_core']
    code_hashes={name:file_sha(import_module('engine.live.data.'+name).__file__) for name in modules}
    manifest=dict(plan,code_hashes=code_hashes,phase='COMPLETE',matrix_spills=matrix.spills,dataset_sha256=hashlib.sha256(json.dumps([p,hashes],sort_keys=True).encode()).hexdigest(),source_hashes=hashes,matrix_rows=len(f),formation_pairs=sum(x['formation_pairs'] for x in coverage),impulse_crossings=sum(x['impulse_crossings'] for x in coverage),reference_events=sum(x['reference_events'] for x in coverage),file_hashes={str(x.relative_to(out)):file_sha(x) for x in sorted(out.rglob('*')) if x.is_file() and x.name!='RUNNING'})
    (out/'summary.json').write_text(json.dumps(manifest,indent=2,allow_nan=False));(out/'RUNNING').unlink();print(json.dumps({k:manifest[k] for k in ['phase','matrix_rows','formation_pairs','impulse_crossings','reference_events','dataset_sha256']},indent=2));return manifest

def main():
    a=argparse.ArgumentParser();a.add_argument('--dataset',required=True);a.add_argument('--output',required=True);a.add_argument('--symbols',nargs='+');a.add_argument('--tfs',nargs='+',type=int,default=[1,3,5,15]);a.add_argument('--window',type=int,default=60);a.add_argument('--rsi-extreme',type=float,default=85);a.add_argument('--delta',type=float,default=3);a.add_argument('--dip',type=float,default=3);a.add_argument('--min-gap',type=int,default=2);a.add_argument('--max-gap',type=int,default=20);a.add_argument('--min-cal',type=int,default=500);a.add_argument('--delay',type=int,choices=[0,1],default=1);a.add_argument('--plan',action='store_true');x=a.parse_args();run(x.dataset,x.output,x.symbols,x.tfs,Config(window_min=x.window,rsi_extreme=x.rsi_extreme,delta=x.delta,dip=x.dip,min_gap=x.min_gap,max_gap=x.max_gap,min_cal=x.min_cal),x.delay,x.plan)
if __name__=='__main__':main()

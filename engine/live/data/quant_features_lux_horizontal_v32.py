"""V3.2: batch validation of frozen V2/V3/V3.1, no trading or refitting."""
import argparse, gzip, hashlib, json, re, shutil, time
from pathlib import Path
from urllib.error import HTTPError
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v31 as v31

VERSION='UQ_LUX_HORIZONTAL_V32'
PILOT={'CTRUSDT','PONSUSDT','TRADOORUSDT','DYMUSDT'}
DAY=86400000
DEFAULT_UNIVERSE='refs/rsi_market_v351_symbols_290.txt'
NARROW=['event_id','symbol','signal_ms','episode_id','volume_ratio','focus_age_hours','range_6h_pct','atr_ratio_6h','volume_ratio_pre_6h','behavior']
POST=['event_id','symbol','horizon_min','status','net_pct']

class EndpointUnavailable(Exception):pass
class PauseDownload(Exception):pass

def hashfile(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def write_json(p,obj):
    p=Path(p);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(obj,indent=2,allow_nan=False));tmp.replace(p)

def universe(path,override=None):
    xs=override.split(',') if override else Path(path).read_text().splitlines()
    xs=[x.strip().upper() for x in xs if x.strip()]
    # Binance's frozen universe also contains Han-character contract names.
    # Keep the exact names; reject separators, punctuation and duplicate symbols.
    invalid=[x for x in xs if not re.fullmatch(r'[A-Z0-9\u3400-\u4DBF\u4E00-\u9FFF]+USDT',x)]
    if not xs:raise ValueError('Invalid universe: empty')
    if invalid:raise ValueError(f'Invalid universe: unsupported symbols {invalid!r}')
    if len(set(xs))!=len(xs):raise ValueError('Invalid universe: duplicate symbols')
    return sorted(xs)

def load_bars(s,start,end,local=None):
    if local:
        for name in (f'{s}_bars.csv.gz',f'{s}.csv.gz',f'{s}.csv'):
            p=Path(local)/name
            if p.is_file():
                b=v1.validate(pd.read_csv(p));return b[b.close_ms.gt(start)&b.close_ms.le(end)].reset_index(drop=True)
        raise FileNotFoundError(s)
    for attempt in range(3):
        try:return v1.download(s,start,end)
        except ValueError as exc:
            if str(exc)=='Sin velas':return pd.DataFrame(columns=v1.COLS)
            raise
        except HTTPError as exc:
            if exc.code in (418,429,451):raise PauseDownload(f'HTTP {exc.code}; stop and resume later') from exc
            if exc.code==400:
                try:code=json.loads(exc.read()).get('code')
                except (ValueError,AttributeError):code=None
                if code==-1121:raise EndpointUnavailable('Binance endpoint: invalid symbol (-1121)') from exc
                raise
            if attempt==2:raise
            time.sleep(3*(attempt+1))
        except (OSError,TimeoutError):
            if attempt==2:raise
            time.sleep(3*(attempt+1))

def coverage(b,start,end):
    expected=(end-start)//v1.STEP
    actual=len(b);first=int(b.close_ms.iloc[0]) if actual else None;last=int(b.close_ms.iloc[-1]) if actual else None
    full=actual==expected and first==start+v1.STEP and last==end and bool(b.close_ms.diff().iloc[1:].eq(v1.STEP).all())
    return dict(expected=int(expected),bars=actual,first_ms=first,last_ms=last,full=bool(full))

def replay(s,b,start,end):
    d,a=v2.scan(b);e,j,o=v3.study(s,b,d,a)
    if len(j)!=len(a) or len(e)!=a.signal_ms.nunique():raise ValueError('Activation reconciliation')
    if e.empty:return e,j,o
    q=v31.enrich(e,{s:b});q=q[q.signal_ms.ge(start)&q.signal_ms.lt(end)].copy()
    ids=set(q.event_id);j=j[j.event_id.isin(ids)].copy();o=o[o.event_id.isin(ids)].copy()
    if len(o)!=len(q)*len(v3.HORIZONS) or o.duplicated(['event_id','horizon_min']).any() or set(o.event_id)!=ids or set(j.event_id)!=ids:raise ValueError('Window reconciliation')
    return q,j,o

def shard(s,root,plan):
    folder=root/'shards'/s;folder.mkdir(parents=True,exist_ok=True);mark=folder/'done.json'
    if mark.exists():
        m=json.loads(mark.read_text())
        if any(hashfile(folder/n)!=h for n,h in m['hashes'].items()):raise ValueError('Shard hash mismatch '+s)
        return m
    start,end=plan['start_ms'],plan['end_ms'];lo=start-plan['warmup_days']*DAY;hi=end+2*DAY
    try:b=load_bars(s,lo,hi,plan['input_dir'])
    except EndpointUnavailable as exc:
        m=dict(symbol=s,coverage=coverage(pd.DataFrame(columns=v1.COLS),lo,hi),status='EXCLUDED_ENDPOINT',reason=str(exc),events=0,members=0,hashes={});write_json(mark,m);return m
    c=coverage(b,lo,hi)
    m=dict(symbol=s,coverage=c,status='EXCLUDED_COVERAGE',events=0,members=0,hashes={})
    if c['full']:
        e,j,o=replay(s,b,start,end);m.update(status='OK',events=len(e),members=len(j))
        files={f'{s}_bars.csv.gz':b}
        if len(e):files.update({'events.csv.gz':e,'members.csv.gz':j,'outcomes.csv.gz':o})
        for n,f in files.items():
            f.to_csv(folder/n,index=False,compression='gzip');m['hashes'][n]=hashfile(folder/n)
    write_json(mark,m);return m

def concat_csv(paths,out):
    with gzip.open(out,'wt',encoding='utf-8',newline='') as dst:
        header=None
        for p in paths:
            with gzip.open(p,'rt',encoding='utf-8',newline='') as src:
                h=src.readline()
                if header is None:header=h;dst.write(h)
                elif h!=header:raise ValueError('Different CSV schema '+str(p))
                shutil.copyfileobj(src,dst)

def global_stats(e,o,population):
    rows=[]
    for rule,q in v31.cohorts(e).items():
        for cd in (-1,0,60,120,240):
            a=v31.select(q,cd);y=o[o.event_id.isin(a.event_id)]
            for h in v3.HORIZONS:
                k=y[y.horizon_min==h];z=k[k.status=='OK'];n=len(z)
                rows.append(dict(rule=rule,cooldown_min=cd,scope='ALL',horizon_min=h,selected=len(k),evaluable=n,censored=len(k)-n,mean_pct=z.net_pct.mean(),median_pct=z.net_pct.median(),positive_pct=100*(z.net_pct>0).mean() if n else np.nan,mean_without_best_pct=z.net_pct.drop(z.net_pct.idxmax()).mean() if n>1 else np.nan,population=population))
    return pd.DataFrame(rows)

def finalize(root,plan,results,errors):
    ok=[r for r in results if r['status']=='OK'];active=[r for r in ok if r['events']]
    if not active:raise ValueError('No eligible activations; inspect coverage.json')
    paths=[root/'shards'/r['symbol'] for r in active]
    e=pd.concat([pd.read_csv(p/'events.csv.gz',usecols=NARROW) for p in paths],ignore_index=True)
    o=pd.concat([pd.read_csv(p/'outcomes.csv.gz',usecols=POST) for p in paths],ignore_index=True)
    if e.event_id.duplicated().any() or o.duplicated(['event_id','horizon_min']).any():raise ValueError('Duplicate global identity')
    s=v31.stats(e,o)
    # ALL = fixed 290 (or explicitly supplied subset); UNSEEN excludes the four development examples.
    fresh=e[~e.symbol.isin(PILOT)]
    val=pd.concat([global_stats(e,o,'ALL'),global_stats(fresh,o[o.event_id.isin(fresh.event_id)],'UNSEEN_SYMBOLS')],ignore_index=True)
    val.to_csv(root/'validation.csv',index=False);s.to_csv(root/'stats.csv',index=False)
    for n in ('events.csv.gz','members.csv.gz','outcomes.csv.gz'):concat_csv([p/n for p in paths],root/n)
    for r in ok:
        n=f"{r['symbol']}_bars.csv.gz";src=root/'shards'/r['symbol']/n;dst=root/n
        if dst.exists():dst.unlink()
        try:dst.hardlink_to(src)
        except OSError:shutil.copyfile(src,dst)
    files=['validation.csv','stats.csv','events.csv.gz','members.csv.gz','outcomes.csv.gz']+[f"{r['symbol']}_bars.csv.gz" for r in ok]
    # Preserve V3.1 schema for existing inspector; explicitly record wrapper and omissions.
    manifest=dict(version=v31.VERSION,runner_version=VERSION,phase='COMPLETE' if not errors else 'PARTIAL',plan=plan,symbols={r['symbol']:{'events':r['events'],'members':r['members']} for r in ok},coverage_excluded=[r['symbol'] for r in results if r['status']=='EXCLUDED_COVERAGE'],endpoint_excluded=[r['symbol'] for r in results if r['status']=='EXCLUDED_ENDPOINT'],errors=errors,fee_bps=v3.FEE_BPS,slip_bps=v3.SLIP_BPS,horizons=list(v3.HORIZONS),events=len(e),hashes={n:hashfile(root/n) for n in files})
    write_json(root/'summary.json',manifest);print(VERSION+'_'+manifest['phase'],len(ok),len(e),flush=True)

def run(a):
    if a.max_new<0:raise ValueError('max-new must be >=0')
    symbols=universe(a.universe,a.symbols);start,end=v1.ms(a.start),v1.ms(a.end)
    if start%DAY or end%DAY or end<=start or a.warmup_days<14:raise ValueError('UTC midnight dates; warmup >=14d')
    if end+2*DAY>int(time.time()*1000)//v1.STEP*v1.STEP:raise ValueError('48h POST not yet available')
    root=Path(a.out);root.mkdir(parents=True,exist_ok=True)
    parents={m.VERSION:hashfile(m.__file__) for m in (v1,v2,v3,v31)}
    plan=dict(version=VERSION,start_ms=start,end_ms=end,warmup_days=a.warmup_days,symbols=symbols,input_dir=str(Path(a.input_dir).resolve()) if a.input_dir else None,parent_hashes=parents,runner_sha256=hashfile(__file__),fee_bps=v3.FEE_BPS,slip_bps=v3.SLIP_BPS)
    pp=root/'plan.json'
    if pp.exists() and json.loads(pp.read_text())!=plan:raise ValueError('Existing plan differs: use new output')
    if (root/'summary.json').exists():raise ValueError('Finalized run is immutable: use new output')
    write_json(pp,plan);results=[];errors={};attempts=0
    for s in symbols:
        done=(root/'shards'/s/'done.json').exists()
        if not done and a.max_new and attempts>=a.max_new:continue
        if not done:attempts+=1
        try:
            r=shard(s,root,plan);results.append(r);print(s,r['status'],r['coverage']['bars'],r['events'],flush=True)
        except PauseDownload as exc:
            print('DOWNLOAD PAUSED',s,str(exc),flush=True);write_json(root/'coverage.json',dict(requested=len(symbols),results=results,errors=errors,paused_symbol=s));return
        except Exception as exc:
            errors[s]=f'{type(exc).__name__}: {exc}';print('ERROR',s,errors[s],flush=True)
        write_json(root/'coverage.json',dict(requested=len(symbols),results=results,errors=errors))
    if len(results)+len(errors)<len(symbols):print('CHECKPOINT',len(results),'/',len(symbols),flush=True);return
    if errors and not a.allow_errors:raise SystemExit('Unresolved errors; rerun same command to retry. --allow-errors finalizes PARTIAL (not shown by V3.1).')
    finalize(root,plan,results,errors)

def compare(runs,out):
    rows=[];plans=[];manifests=[]
    if len(runs)<3 or len({Path(p).name for p in runs})!=len(runs):raise ValueError('At least three distinct runs required')
    for path in runs:
        p=Path(path);m=json.loads((p/'summary.json').read_text());pl=m['plan']
        if m.get('runner_version')!=VERSION or m['phase']!='COMPLETE':raise ValueError('Complete V3.2 required')
        if hashfile(p/'validation.csv')!=m['hashes']['validation.csv']:raise ValueError('Validation hash mismatch')
        q=pd.read_csv(p/'validation.csv');q['window']=p.name;q['start_utc']=v1.utc(pl['start_ms']);q['end_utc']=v1.utc(pl['end_ms']);q['covered_symbols']=np.where(q.population=='UNSEEN_SYMBOLS',len(set(m['symbols'])-PILOT),len(m['symbols']));q['requested_symbols']=np.where(q.population=='UNSEEN_SYMBOLS',len(set(pl['symbols'])-PILOT),len(pl['symbols']));rows.append(q);plans.append(pl);manifests.append(m)
    first=plans[0];keys=['symbols','warmup_days','parent_hashes','runner_sha256','fee_bps','slip_bps']
    if any(any(p[k]!=first[k] for k in keys) for p in plans):raise ValueError('Incompatible frozen plans')
    ordered=sorted(plans,key=lambda p:p['start_ms']);months={str(v1.utc(p['start_ms']))[:7] for p in ordered}
    if len(months)!=len(plans) or any(p['end_ms']-p['start_ms']!=15*DAY for p in ordered) or any(a['end_ms']>b['start_ms'] for a,b in zip(ordered,ordered[1:])):raise ValueError('Require disjoint 15d windows in distinct months')
    common=set.intersection(*(set(m['symbols']) for m in manifests));common_new=common-PILOT
    if not common:raise ValueError('No common covered symbols')
    for path,m in zip(runs,manifests):
        p=Path(path);pl=m['plan']
        for n in ('events.csv.gz','outcomes.csv.gz'):
            if hashfile(p/n)!=m['hashes'][n]:raise ValueError('Hash mismatch '+n)
        e=pd.read_csv(p/'events.csv.gz',usecols=NARROW);o=pd.read_csv(p/'outcomes.csv.gz',usecols=POST)
        for pop,syms in [('COMMON_ALL',common),('COMMON_UNSEEN',common_new)]:
            f=e[e.symbol.isin(syms)];z=global_stats(f,o[o.symbol.isin(syms)],pop);z['window']=p.name;z['start_utc']=v1.utc(pl['start_ms']);z['end_utc']=v1.utc(pl['end_ms']);z['covered_symbols']=len(syms);z['requested_symbols']=len(pl['symbols']);rows.append(z)
    q=pd.concat(rows,ignore_index=True);out=Path(out);out.mkdir(parents=True,exist_ok=False);q.to_csv(out/'windows.csv',index=False);write_json(out/'common_symbols.json',{'common_all':sorted(common),'common_unseen':sorted(common_new)})
    g=q.groupby(['population','rule','cooldown_min','horizon_min'],dropna=False)
    z=g.agg(windows=('window','nunique'),positive_windows=('mean_pct',lambda x:int((x>0).sum())),positive_median_windows=('median_pct',lambda x:int((x>0).sum())),min_evaluable=('evaluable','min'),total_evaluable=('evaluable','sum'),worst_mean_pct=('mean_pct','min'),worst_mean_without_best_pct=('mean_without_best_pct','min'),mean_of_window_means_pct=('mean_pct','mean')).reset_index()
    z['positive_all_windows']=(z.windows==len(plans))&(z.positive_windows==len(plans));z.to_csv(out/'comparison.csv',index=False);print('COMPARE COMPLETE',len(plans),flush=True)

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='mode',required=True);r=sub.add_parser('run');r.add_argument('--out',required=True);r.add_argument('--start',required=True);r.add_argument('--end',required=True);r.add_argument('--universe',default=DEFAULT_UNIVERSE);r.add_argument('--symbols');r.add_argument('--warmup-days',type=int,default=14);r.add_argument('--input-dir');r.add_argument('--max-new',type=int,default=0);r.add_argument('--allow-errors',action='store_true');c=sub.add_parser('compare');c.add_argument('--runs',nargs='+',required=True);c.add_argument('--out',required=True);a=p.parse_args();run(a) if a.mode=='run' else compare(a.runs,a.out)
if __name__=='__main__':main()

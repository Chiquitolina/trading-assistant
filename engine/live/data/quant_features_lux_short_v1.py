"""Offline native SHORT breakdowns. Immutable LONG parents; no orders."""
import argparse,json
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v32 as v32
VERSION='UQ_LUX_SHORT_V1'; STEP=v1.STEP; DAY=v32.DAY; TTL=v2.TTL; TOL=.0035
RULES=('ALL','VOL4','AGE24','BASE3','AGE24_BASE3','VOL4_CONTRACTION','VOL4_REJECTION','VOL4_CONTINUATION','VOL4_OTHER','SHORT_A','SHORT_B','SHORT_C','SHORT_D','SHORT_E','SHORT_F')
LABELS=dict(zip(RULES,('Todas','Volumen >=4x','Volumen + edad >=24h','Volumen + rango 6h <=3%','Volumen + edad + base','Volumen + contracción','Volumen + pérdida de nivel recuperado','Volumen + continuación bajista','Volumen + OTHER','NUEVA SHORT A | OTHER + 6 < volumen <=20','NUEVA SHORT B | A + -4 <= retorno < -2%','NUEVA SHORT C | A + base máxima 3,4,6h','EXPERIMENTAL D | agotamiento','EXPERIMENTAL E | falsa ruptura alcista','EXPERIMENTAL F | compresión contra soporte')))

def snapshot(x):
    if len(x)<24:return []
    out=[];times=x.close_ms.to_numpy();cl=x.close.to_numpy()
    def add(f,c,a):
        out.append(dict(family=f,center=c,low=c*(1-TOL/2),high=c*(1+TOL/2),anchors=tuple(k[0] for k in a),known_ms=max(k[2] for k in a)))
    for h in (12,24,48,72,168):
        n=2*h
        if len(x)>=n:
            i=len(x)-n+int(np.argmin(x.low.to_numpy()[-n:]));c=float(x.low.iloc[i]);add(f'RANGE_LOW_{h}H',c,[(int(times[i]),c,int(times[i]))])
    def clusters(f,ps,require_high=False,mixed=None):
        groups=[]
        for k in sorted(ps,key=lambda z:(z[1],z[0])):
            if groups and k[1]/groups[-1][0][1]-1<=TOL:groups[-1].append(k)
            else:groups.append([k])
        for g in groups:
            a=[]
            for k in sorted(g):
                if not a or k[0]-a[-1][0]>=4*STEP:a.append(k)
            if len(a)<2:continue
            if mixed is not None and not (any(k in mixed[0] for k in a) and any(k in mixed[1] for k in a)):continue
            c=float(np.median([k[1] for k in a]))
            if require_high and not np.any((times>=a[-1][2])&(cl>c*(1+TOL/2))):continue
            add(f,c,a)
    clusters('PIVOT_LOW_CLUSTER',v2.pivots(x,'LOW'));clusters('REGAINED_RESISTANCE_BREAKDOWN',v2.pivots(x,'HIGH'),True)
    y=x.copy();y['high']=y['low']=y.close;hi=v2.pivots(y,'HIGH');lo=v2.pivots(y,'LOW')
    clusters('CLOSE_LOW_CLUSTER',lo);clusters('CLOSE_HIGH_CLUSTER',hi);clusters('CLOSE_MIXED_CLUSTER',hi+lo,mixed=(hi,lo))
    assert all(a['known_ms']<=times[-1] for a in out)
    return out

def behavior(w,z):
    f=v31.pre_features(w,SimpleNamespace(focus_center=z['center'],focus_low=z['low'],focus_high=z['high'],focus_first_seen_ms=z['first'],return_24h_pct=0))
    neutral={k:v for k,v in f.items() if k.startswith(('base_','range_ratio_','atr_ratio_','volume_ratio_pre_'))}
    x=w[w.close_ms>=z['first']];below=x.close.lt(z['low']);above=x.close.gt(z['high']);regained=above & below.cummax().shift(fill_value=False)
    cross=above & x.close.shift().le(z['high']) & below.cummax().shift(fill_value=False)
    last=int(x.loc[cross,'close_ms'].iloc[-1]) if cross.any() else None
    p=float(w.close.iloc[-1]);r24=100*(p/float(w.close.iloc[-49])-1) if len(w)>=49 else np.nan
    touch=(x.low<=z['high'])&(x.high>=z['low']);t=touch.to_numpy();hs=x.high.to_numpy();ls=x.low.to_numpy();ends=np.flatnonzero(t & ~np.r_[t[1:],False]);starts=np.flatnonzero(t & ~np.r_[False,t[:-1]])
    excursions=[]
    for a,b in zip(ends[:-1],starts[1:]):
        if b>a+1:excursions.append(100*(float(hs[a+1:b].max())/z['high']-1) if np.all(ls[a+1:b]>z['high']) else 0.)
    compress=len(excursions)>=3 and excursions[-3]>0 and excursions[-2]>0 and 0<excursions[-1]<=.85*excursions[-2] and excursions[-2]<=.85*excursions[-3]
    recent=w.iloc[-49:];cc=recent.close.to_numpy();runup=100*np.max(cc/np.minimum.accumulate(cc)-1) if len(cc)==49 else np.nan
    c=w.close.to_numpy()[-9:];travel=np.abs(np.diff(c)).sum();eff=abs(c[-1]-c[0])/travel if len(c)==9 and travel>0 else np.nan
    decline=100*(1-p/float(recent.high.max())) if len(cc)==49 else np.nan
    return dict(neutral,behavior='REJECTION' if regained.any() else ('CONTINUATION' if r24<0 else ('OTHER' if np.isfinite(r24) else 'UNKNOWN')),regained_resistance_pre=bool(regained.any()),known_above_closes=int(above.sum()),known_below_closes=int(below.sum()),touch_runs=len(starts),runup_24h_pct=runup,decline_from_high_24h_pct=decline,efficiency_4h=eff,last_upcross_ms=float(last) if last is not None else np.nan,failed_upcross_6h=bool(last is not None and int(w.close_ms.iloc[-1])-last<=6*3600000),compression_pre=bool(compress),completed_excursions=len(excursions),exhaustion_pre=bool(runup>=8 and eff<=.5 and decline>=2))

def short_net(entry,exit,fee=4.,slip=1.):
    sell=entry*(1-slip/10000);buy=exit*(1+slip/10000)
    return 100*((sell-buy)-fee/10000*(sell+buy))/sell

def outcome(b,i,h):
    t=int(b.close_ms.iloc[i]);n=h//30;w=b.iloc[i+1:i+1+n];r=dict(horizon_min=h,entry_ms=t,exit_ms=t+n*STEP,status='CENSORED',entry=np.nan,exit=np.nan,gross_pct=np.nan,net_pct=np.nan,mfe_pct=np.nan,mae_pct=np.nan)
    if len(w)!=n or not np.array_equal(w.close_ms.to_numpy(),t+STEP*np.arange(1,n+1)):return r
    e=float(w.open.iloc[0]);p=float(w.close.iloc[-1]);return dict(r,status='OK',entry=e,exit=p,gross_pct=100*(1-p/e),net_pct=short_net(e,p),mfe_pct=100*(1-w.low.min()/e),mae_pct=100*(1-w.high.max()/e))

def study(symbol,b,start,end):
    b=v1.validate(b);events=[];members=[];post=[];mem={};begin=0;last_event=None;episode=None
    for i,r in enumerate(b.itertuples(index=False)):
        t=int(r.close_ms);gap=i==0 or t-int(b.close_ms.iloc[i-1])!=STEP
        if gap:mem={};begin=i;last_event=None
        prior=t-STEP;mem={k:z for k,z in mem.items() if prior-z['last']<=TTL}
        if not gap and start<=t<end:
            p=float(b.close.iloc[i-1]);hit=[z for z in mem.values() if p>=z['low'] and r.close<z['low']]
            if hit:
                hit.sort(key=lambda z:(z['low'],z['id']));z=hit[0];eid=f'{symbol}:SHORT:{t}';w=b.iloc[begin:i];hist=w.quote_volume.iloc[-20:];vr=float(r.quote_volume/hist.median()) if len(hist)==20 and hist.median()>0 else np.nan
                below=[k['high'] for k in mem.values() if k['high']<r.close];room=100*(1-max(below)/r.close) if below else np.nan
                if last_event is None or t-last_event!=STEP:episode=t
                last_event=t
                e=dict(event_id=eid,symbol=symbol,side='SHORT',signal_ms=t,asof_ms=prior,decision_ms=t,episode_id=f'{symbol}:SHORT:{episode}',levels=len(hit),focus_id=z['id'],focus_center=z['center'],focus_low=z['low'],focus_high=z['high'],focus_first_seen_ms=z['first'],focus_last_seen_ms=z['last'],focus_age_hours=(prior-z['first'])/3600000,focus_families='|'.join(sorted(z['families'])),focus_anchors=len(z['anchors']),pre_close=p,signal_close=r.close,signal_return_pct=100*(r.close/p-1),penetration_pct=100*(1-r.close/z['low']),volume_ratio=vr,room_pct=room,room_known=bool(below),memory_count_pre=len(mem))
                e.update(v3.features(w));e.update(behavior(w,z));events.append(e)
                for k in hit:members.append(dict(event_id=eid,symbol=symbol,signal_ms=t,memory_id=k['id'],center=k['center'],low=k['low'],high=k['high'],first_seen_ms=k['first'],last_seen_ms=k['last'],families='|'.join(sorted(k['families'])),anchors=len(k['anchors'])))
                for h in v3.HORIZONS:post.append(dict(event_id=eid,symbol=symbol,signal_ms=t,**outcome(b,i,h)))
        if t>=end:break
        mem={k:z for k,z in mem.items() if t-z['last']<=TTL}
        for a in snapshot(b.iloc[max(begin,i-335):i+1]):
            k=v2._key(a['center'])
            if k not in mem:mem[k]=dict(id=f'{int(b.close_ms.iloc[begin])}:{t}:{k:.15g}',center=a['center'],low=a['low'],high=a['high'],first=t,last=t,families=set(),anchors=set())
            z=mem[k];z['last']=t;z['families'].add(a['family']);z['anchors'].update(a['anchors'])
    return pd.DataFrame(events),pd.DataFrame(members),pd.DataFrame(post)

def cohorts(e):
    v=e[e.volume_ratio>=4];a=v[v.focus_age_hours>=24];other=v[v.behavior=='OTHER'];new=other[other.volume_ratio.gt(6)&other.volume_ratio.le(20)]
    return dict(zip(RULES,(e,v,a,v[v.range_6h_pct<=3],a[a.range_6h_pct<=3],v[(v.atr_ratio_6h<=.75)&(v.volume_ratio_pre_6h<=.75)],v[v.behavior=='REJECTION'],v[v.behavior=='CONTINUATION'],other,new,new[new.signal_return_pct.ge(-4)&new.signal_return_pct.lt(-2)],new[new.base_hours_3pct.isin([3,4,6])],v[v.exhaustion_pre],v[v.failed_upcross_6h],v[v.compression_pre])))

def stats(e,o):
    rows=[]
    for pop,ee in [('ALL',e),('UNSEEN_SYMBOLS',e[~e.symbol.isin(v32.PILOT)])]:
        for rule,q in cohorts(ee).items():
            for cd in (-1,0,60,120,240):
                s=v31.select(q,cd);p=o[o.event_id.isin(s.event_id)]
                for h in v3.HORIZONS:
                    x=p[p.horizon_min==h];k=x[x.status=='OK'];n=len(k);r=k.net_pct
                    rows.append(dict(population=pop,rule=rule,cooldown_min=cd,horizon_min=h,selected=len(x),evaluable=n,censored=len(x)-n,mean_pct=r.mean(),median_pct=r.median(),positive_pct=100*(r>0).mean() if n else np.nan,mean_without_best_pct=r.drop(r.idxmax()).mean() if n>1 else np.nan,instants=k.signal_ms.nunique(),mean_by_instant_pct=k.groupby('signal_ms').net_pct.mean().mean()))
    return pd.DataFrame(rows)

def run(a):
    src=Path(a.run).resolve();out=Path(a.out);m=json.loads((src/'summary.json').read_text())
    if m.get('phase')!='COMPLETE':raise ValueError('Complete parent required')
    if a.pilot:
        if m.get('version')!=v1.VERSION or not a.start or not a.end:raise ValueError('Pilot requires V1 and dates')
        start,end=v1.ms(a.start),v1.ms(a.end);warmup=7
    else:
        if m.get('runner_version')!=v32.VERSION or a.start or a.end:raise ValueError('V3.2 parent, inherited dates required')
        start,end=m['plan']['start_ms'],m['plan']['end_ms'];warmup=m['plan']['warmup_days']
    syms=v32.universe('',a.symbols) if a.symbols else sorted(m['symbols'])
    if end<=start or not set(syms)<=set(m['symbols']) or a.max_new<0:raise ValueError('Invalid plan')
    plan=dict(version=VERSION,parent=str(src),parent_sha256=v32.hashfile(src/'summary.json'),start_ms=start,end_ms=end,symbols=syms,pilot=bool(a.pilot),source_sha256={z.__name__:v32.hashfile(z.__file__) for z in (v1,v2,v3,v31,v32)},engine_sha256=v32.hashfile(__file__),fee_bps=4,slip_bps=1,funding='NOT_INCLUDED')
    out.mkdir(parents=True,exist_ok=True);pp=out/'plan.json'
    if (out/'summary.json').exists():raise ValueError('Finalized run immutable')
    if pp.exists() and json.loads(pp.read_text())!=plan:raise ValueError('Plan changed; use new output')
    v32.write_json(pp,plan);records=[];new=0
    for s in syms:
        folder=out/'shards'/s;folder.mkdir(parents=True,exist_ok=True);marker=folder/'done.json'
        if marker.exists():
            rec=json.loads(marker.read_text())
            if any(v32.hashfile(folder/n)!=d for n,d in rec['hashes'].items()):raise ValueError('Shard hash mismatch '+s)
        else:
            if a.max_new and new>=a.max_new:continue
            new+=1;n=s+'_bars.csv.gz';path=src/n
            if v32.hashfile(path)!=m['hashes'][n]:raise ValueError('Parent bars hash mismatch '+s)
            b=v1.validate(pd.read_csv(path));need=start-warmup*DAY
            if int(b.close_ms.iloc[0])>need+STEP or int(b.close_ms.iloc[-1])<end+2*DAY or not b.close_ms.diff().iloc[1:].eq(STEP).all():raise ValueError('Missing full PRE/POST '+s)
            e,j,o=study(s,b,start,end);rec=dict(symbol=s,events=len(e),members=len(j),bars=len(b),hashes={})
            if len(e):
                if len(o)!=len(e)*len(v3.HORIZONS) or set(e.event_id)!=set(j.event_id) or e.event_id.duplicated().any():raise ValueError('Reconciliation')
                for name,f in [('events.csv.gz',e),('members.csv.gz',j),('outcomes.csv.gz',o)]:f.to_csv(folder/name,index=False);rec['hashes'][name]=v32.hashfile(folder/name)
            v32.write_json(marker,rec)
        records.append(rec);print(s,'SHORT OK',rec['bars'],rec['events'],flush=True)
    v32.write_json(out/'coverage.json',dict(requested=len(syms),records=records))
    if len(records)<len(syms):print('SHORT CHECKPOINT',len(records),'/',len(syms),flush=True);return
    active=[out/'shards'/r['symbol'] for r in records if r['events']]
    if not active:
        v32.write_json(out/'summary.json',dict(version=VERSION,phase='EMPTY',plan=plan,events=0,hashes={}));print('SHORT EMPTY');return
    files=['events.csv.gz','members.csv.gz','outcomes.csv.gz']
    for n in files:v32.concat_csv([p/n for p in active],out/n)
    e=pd.read_csv(out/files[0]);o=pd.read_csv(out/files[2])
    if e.event_id.duplicated().any() or o.duplicated(['event_id','horizon_min']).any():raise ValueError('Duplicate identities')
    stats(e,o).to_csv(out/'stats.csv',index=False);files+=['stats.csv','coverage.json','plan.json']
    v32.write_json(out/'summary.json',dict(version=VERSION,phase='COMPLETE',plan=plan,events=len(e),symbols={r['symbol']:r['events'] for r in records},hashes={n:v32.hashfile(out/n) for n in files}));print(VERSION+'_COMPLETE',len(records),len(e),flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--symbols');p.add_argument('--max-new',type=int,default=0);p.add_argument('--pilot',action='store_true');p.add_argument('--start');p.add_argument('--end');run(p.parse_args())
if __name__=='__main__':main()

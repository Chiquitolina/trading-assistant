"""V3.4A offline multiperiod workbench. Parents and V333 preparation are read-only."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from engine.live.data import quant_features_lux_horizontal_v31 as v31
from engine.live.data import quant_features_lux_horizontal_v3 as v3
from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_short_v1 as sh

VERSION='UQ_LUX_MULTI_PERIOD_V34A'
GRID=np.arange(1,21)/4
RULES={'LONG':v33.RULES,'SHORT':sh.RULES}
HORIZONS=v33.HORIZONS
MIN=60000
KEY=['side','rule','population','cooldown_min','horizon_min']
MKEY=KEY+['tp_pct','sl_pct','resolution_min','mode','fee_bps','slip_bps','stress_slip_bps']
TRADE_COLS=['event_id','symbol','side','signal_ms','entry_ms','exit_ms','priority','entry_price','exit_price','net_pct','reason','ambiguous','open_mismatch_entry_bps','open_mismatch_path_bps']

def manifest(p):return json.loads((Path(p)/'summary.json').read_text())
def digest(p):return v32.hashfile(Path(p)/'summary.json')
def checked(p,m,n):return v33.checked(Path(p),m,n)
def dates(m):
    p=m['plan'];a,b=int(p['start_ms']),int(p['end_ms'])
    if b<=a:raise ValueError('Invalid period')
    return a,b

def side_of(m):
    if m.get('runner_version')==v32.VERSION and m.get('version')==v31.VERSION:return 'LONG'
    if m.get('version')==sh.VERSION and not m.get('plan',{}).get('pilot',True):return 'SHORT'
    return None

def catalog(root):
    """Only complete research parents with explicit evaluation windows. No arbitrary file imports."""
    out=[]
    for p in sorted(Path(root).glob('*')):
        try:m=manifest(p);side=side_of(m)
        except (OSError,ValueError):continue
        if not side or m.get('phase')!='COMPLETE':continue
        a,b=dates(m);out.append(dict(path=p,side=side,start_ms=a,end_ms=b,symbols=len(m['symbols']),universe=tuple(sorted(m['symbols'])),events=int(m['events']),manifest_sha=digest(p)))
    return out

def assert_periods(items):
    for side in {i['side'] for i in items}:
        ranges=sorted((i['start_ms'],i['end_ms']) for i in items if i['side']==side)
        if any(b>c for (_,b),(c,_) in zip(ranges,ranges[1:])):raise ValueError('Overlapping periods in '+side+'; choose full month OR its subset')

def screen_rows(root,p):
    p=Path(p);m=manifest(p);side=side_of(m)
    if not side or m['phase']!='COMPLETE':raise ValueError('Invalid research parent')
    if side=='SHORT':q=checked(p,m,'stats.csv')
    else:
        q=None
        for x in sorted(Path(root).glob('*')):
            try:s=manifest(x)
            except (OSError,ValueError):continue
            if s.get('kind')=='SCREEN' and s.get('version')==v33.VERSION and s.get('phase')=='COMPLETE' and s.get('parent_sha256')==digest(p):
                q=checked(x,s,'screen.csv');break
        if q is None:
            q=checked(p,m,'stats.csv');q=q[q.scope=='ALL'].copy();q['population']='ALL'
    a,b=dates(m);q=q.assign(side=side,period=p.name,start_ms=a,end_ms=b,fee_bps=float(m.get('fee_bps',m['plan'].get('fee_bps',4))),slip_bps=float(m.get('slip_bps',m['plan'].get('slip_bps',1))))
    if q.duplicated(KEY).any():raise ValueError('Duplicate screen keys')
    return q

def aggregate(df,keys,expected,mean='mean_pct',wins='positive_pct'):
    """Pool by opportunity counts, never average monthly means. No rank if period missing."""
    rows=[]
    for k,g in df.groupby(keys,dropna=False,sort=False):
        if g.period.duplicated().any():raise ValueError('Duplicate run per configuration')
        r=dict(zip(keys,k if isinstance(k,tuple) else (k,)))
        need=set(expected[r['side']]);valid=g[(g.evaluable>0)&g[mean].notna()];n=int(valid.evaluable.sum());complete=set(valid.period)==need and len(g)==len(need) and (g.evaluable+g.get('no_entry',0)==g.selected).all()
        r.update(periods=len(g),required_periods=len(need),positive_periods=int((valid[mean]>0).sum()),selected=int(g.selected.sum()),evaluable=n,complete=bool(complete),mean_pct=float((valid[mean]*valid.evaluable).sum()/n) if n else np.nan,positive_pct=float((valid[wins]*valid.evaluable).sum()/n) if n else np.nan,worst_period_pct=float(valid[mean].min()) if n else np.nan,stability_std_pct=float(valid[mean].std(ddof=0)) if n else np.nan)
        if 'gain_sum' in g:
            gain=float(g.gain_sum.sum());loss=float(g.loss_sum.sum());r['profit_factor']=gain/loss if loss else np.inf if gain else np.nan
            r['stress_mean_pct']=float((valid.stress_mean_pct*valid.evaluable).sum()/n) if n else np.nan
        rows.append(r)
    return pd.DataFrame(rows)

def read_parent(p):
    p=Path(p);m=manifest(p);side=side_of(m)
    if not side or m['phase']!='COMPLETE':raise ValueError('Require COMPLETE V32 or nonpilot SHORT')
    a,b=dates(m);e=checked(p,m,'events.csv.gz')
    if len(e)!=m['events'] or e.event_id.duplicated().any() or e.duplicated(['symbol','signal_ms']).any():raise ValueError('Invalid event identity')
    if not (e.signal_ms-e.asof_ms).eq(v1.STEP).all() or not (e.focus_first_seen_ms<=e.asof_ms).all() or not (e.focus_last_seen_ms<=e.asof_ms).all() or not e.signal_ms.between(a,b-1).all():raise ValueError('Invalid signal availability/window')
    if not set(e.symbol)<=set(m['symbols']):raise ValueError('Invalid symbol')
    if side=='SHORT':
        bp=Path(m['plan']['parent']);bm=manifest(bp)
        if digest(bp)!=m['plan']['parent_sha256'] or dates(bm)!=(a,b) or side_of(bm)!='LONG' or not set(m['symbols'])<=set(bm['symbols']):raise ValueError('SHORT source mismatch')
    else:bp,bm=p,m
    return m,side,e,bp,bm

def path(b,t,step,hmax,side):
    ts=b.close_ms.to_numpy();i=np.searchsorted(ts,t+step);w=b.iloc[i:i+hmax];n=len(w)
    if not n:return None
    bad=np.flatnonzero(w.close_ms.to_numpy()!=t+step*np.arange(1,n+1));n=int(bad[0]) if len(bad) else n
    if not n:return None
    w=w.iloc[:n];entry=float(w.open.iloc[0]);op=w.open.to_numpy()/entry;hi=w.high.to_numpy()/entry;lo=w.low.to_numpy()/entry;cl=w.close.to_numpy()/entry
    if side=='LONG':ti=np.searchsorted(np.maximum.accumulate(hi),1+GRID/100);si=np.searchsorted(np.maximum.accumulate(-lo),-(1-GRID/100))
    else:ti=np.searchsorted(np.maximum.accumulate(-lo),-(1-GRID/100));si=np.searchsorted(np.maximum.accumulate(hi),1+GRID/100)
    return entry,n,op,cl,ti,si

def net(side,raw,fee,slip):
    if side=='LONG':return 100*(raw*(1-slip/10000)*(1-fee/10000)/((1+slip/10000)*(1+fee/10000))-1)
    return sh.short_net(1,raw,fee,slip)

def grid(p,h,side,fee,slip,stress):
    if p is None or p[1]<h:return None
    entry,n,op,cl,ti,si=p;d=1 if side=='LONG' else -1;tp=1+d*GRID[:,None]/100;sl=1-d*GRID[None,:]/100
    ti=np.broadcast_to(ti[:,None],(20,20));si=np.broadcast_to(si[None,:],(20,20));k=np.minimum(ti,si);hit=k<h;opening=op[np.minimum(k,h-1)];dual=hit&(ti==si)
    amb=dual&(d*(opening-tp)<0)&(d*(opening-sl)>0);take=hit&((ti<si)|(dual&(d*(opening-tp)>=0)));stop=hit&~take
    stopprice=np.minimum(opening,sl) if d==1 else np.maximum(opening,sl)
    raw=np.where(take,tp,np.where(stop,stopprice,cl[h-1]));duration=np.where(hit,k+1,h)
    return net(side,raw,fee,slip),net(side,np.where(amb,tp,raw),fee,slip),net(side,raw,fee,slip+stress),duration,amb,np.where(take,'TP',np.where(stop,'SL','TIME')),raw*entry

def retest(b,r,side):
    # first band touch + reconfirming minute close; no intraminute order assumption
    t=int(r.signal_ms);ts=b.close_ms.to_numpy();i=np.searchsorted(ts,t+MIN);touched=False
    for k in range(i,i+60):
        if k>=len(b) or ts[k]!=t+(k-i+1)*MIN:raise ValueError('Missing retest minutes')
        z=b.iloc[k]
        if (side=='LONG' and z.close<r.focus_low) or (side=='SHORT' and z.close>r.focus_high):return None
        touched=touched or (z.low<=r.focus_high and z.high>=r.focus_low)
        if touched and ((side=='LONG' and z.close>r.focus_high) or (side=='SHORT' and z.close<r.focus_low)):return int(ts[k])
    return None

def prepared_info(prep,bp,bm,needed):
    prep=Path(prep);m=manifest(prep);pl=m['plan'];a,b=dates(bm)
    if m.get('version')!=v33.VERSION or m.get('kind')!='MINUTES' or m.get('phase')!='COMPLETE' or pl['parent_sha256']!=digest(bp) or (pl['start_ms'],pl['end_ms'])!=(a,b):raise ValueError('Minute preparation not COMPLETE or wrong parent')
    rec={r['symbol']:r for r in m['records']}
    if len(rec)!=len(m['records']) or set(rec)!=set(pl['symbols']) or not set(needed)<=set(rec):raise ValueError('Missing prepared symbols; no silent subset')
    if any(not r['full'] or r['reconciliation'].get('blocking_mismatch',r['reconciliation'].get('mismatch',1)) or r['reconciliation'].get('missing_groups',1) for r in rec.values()):raise ValueError('Unresolved reconciliation')
    return m,rec

def run(a):
    if Path(a.out).exists():raise ValueError('Output already exists; choose a new immutable run directory')
    p=Path(a.run);m,side,e,bp,bm=read_parent(p);start,end=dates(m);rules=list(dict.fromkeys(a.rules or RULES[side]));hs=sorted(set(a.horizons or (HORIZONS if a.prepared else v3.HORIZONS)));res=1 if a.prepared else 30
    if any(r not in RULES[side] for r in rules) or any(h not in HORIZONS or h%res for h in hs) or a.ref_h not in hs or a.tp not in GRID or a.sl not in GRID:raise ValueError('Invalid rules/horizons/reference grid')
    if a.mode!='CONFIRM' and not a.prepared:raise ValueError('Retest requires 1m')
    if not np.isfinite([a.fee,a.slip,a.stress]).all() or min(a.fee,a.slip,a.stress)<0 or max(a.fee,a.slip+a.stress)>=10000:raise ValueError('Invalid costs')
    e=e[~e.symbol.isin(v32.PILOT)] if a.population=='UNSEEN_SYMBOLS' else e;co=(v33.cohorts(e) if side=='LONG' else sh.cohorts(e));qs={r:v31.select(co[r],a.cooldown) for r in rules};needed=set().union(*(set(q.symbol) for q in qs.values()));pm,rec=prepared_info(a.prepared,bp,bm,needed) if a.prepared else (None,{})
    # Store one reference trade per selected rule, grid aggregates for all. Never rank by POST.
    stats={(r,h):np.zeros((7,20,20)) for r in rules for h in hs};counts={(r,h):0 for r in rules for h in hs};entered={r:0 for r in rules};tr=[];ii=int(a.tp*4)-1;jj=int(a.sl*4)-1
    membership={}
    for r,q in qs.items():
        for eid in q.event_id:membership.setdefault(eid,[]).append(r)
    for s,g in e[e.event_id.isin(membership)].groupby('symbol',sort=True):
        audit={}
        if res==30:b=v1.validate(checked(bp,bm,s+'_bars.csv.gz'))
        else:
            rr=rec[s];name=s+'_1m.csv.gz';file=Path(a.prepared)/'minutes'/name
            if v32.hashfile(file)!=rr['hashes'][name]:raise ValueError('Minute hash mismatch '+s)
            b=v33.validate_minute(pd.read_csv(file,float_precision='round_trip'))
            audit={int(d['close_ms'])-v1.STEP:abs(float(d['open_diff_bps'])) for d in rr['reconciliation'].get('details',[]) if d['status']=='OPEN_MISMATCH_ACCEPTED'}
        for x in g.itertuples(index=False):
            t=int(x.signal_ms) if a.mode=='CONFIRM' else retest(b,x,side)
            if t is None:continue
            rr=membership[x.event_id];pp=path(b,t,res*MIN,max(hs)//res,side)
            for r in rr:entered[r]+=1
            for h in hs:
                z=grid(pp,h//res,side,a.fee,a.slip,a.stress)
                if z is None:raise ValueError('Incomplete trade path '+x.event_id)
                low,high,stress,du,amb,reason,raw=z
                for r in rr:
                    stats[r,h]+=np.stack([low,high,low>0,np.maximum(low,0),np.maximum(-low,0),amb,stress]);counts[r,h]+=1
                    if h==a.ref_h:
                        endt=t+int(du[ii,jj])*res*MIN
                        tr.append(dict(rule=r,event_id=x.event_id,symbol=s,side=side,signal_ms=int(x.signal_ms),entry_ms=t,exit_ms=endt,priority=float(x.volume_ratio) if np.isfinite(x.volume_ratio) else 0.,entry_price=pp[0],exit_price=float(raw[ii,jj]),net_pct=float(low[ii,jj]),reason=str(reason[ii,jj]),ambiguous=bool(amb[ii,jj]),open_mismatch_entry_bps=audit.get(t,0.),open_mismatch_path_bps=max((val for tm,val in audit.items() if t<=tm<endt),default=0.)))
        print('V34 MATRIX',s,len(g),flush=True)
    rows=[]
    for (r,h),z in stats.items():
        n=counts[r,h]
        if n!=entered[r]:raise ValueError('Incomplete evaluation')
        for i,tp in enumerate(GRID):
            for j,sl in enumerate(GRID):
                a0,b0,w,g,l,amb,stress=z[:,i,j];rows.append(dict(side=side,rule=r,population=a.population,cooldown_min=a.cooldown,horizon_min=h,tp_pct=tp,sl_pct=sl,resolution_min=res,mode=a.mode,fee_bps=a.fee,slip_bps=a.slip,stress_slip_bps=a.stress,selected=len(qs[r]),evaluable=n,no_entry=len(qs[r])-n,mean_pct=a0/n if n else np.nan,mean_favorable_pct=b0/n if n else np.nan,positive_pct=100*w/n if n else np.nan,gain_sum=g,loss_sum=l,ambiguous_bars=int(amb),stress_mean_pct=stress/n if n else np.nan))
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);pd.DataFrame(rows).to_csv(out/'matrix.csv',index=False);pd.DataFrame(tr,columns=['rule']+TRADE_COLS).to_csv(out/'reference_trades.csv.gz',index=False)
    v32.write_json(out/'summary.json',dict(version=VERSION,kind='MATRIX',phase='COMPLETE',parent=str(p.resolve()),parent_sha256=digest(p),start_ms=start,end_ms=end,side=side,symbols=sorted(m['symbols']),prepared=str(Path(a.prepared).resolve()) if a.prepared else None,prepared_sha256=digest(a.prepared) if a.prepared else None,rules=rules,population=a.population,cooldown=a.cooldown,resolution_min=res,mode=a.mode,horizons=hs,ref_h=a.ref_h,tp=a.tp,sl=a.sl,fee_bps=a.fee,slip_bps=a.slip,stress_slip_bps=a.stress,funding='NOT_INCLUDED',hashes={n:v32.hashfile(out/n) for n in ('matrix.csv','reference_trades.csv.gz')}));print('V34 MATRIX COMPLETE',len(rows),len(tr),flush=True)

def matrix_catalog(root,parents):
    ids={i['manifest_sha']:i for i in parents};out=[]
    for p in sorted(Path(root).glob('*')):
        try:m=manifest(p)
        except (OSError,ValueError):continue
        if m.get('version')==VERSION and m.get('phase')=='COMPLETE' and m.get('parent_sha256') in ids:
            i=ids[m['parent_sha256']]
            if (m['side'],m['start_ms'],m['end_ms'])!=(i['side'],i['start_ms'],i['end_ms']):raise ValueError('Matrix parent window mismatch')
            out.append((p,m,i))
    return out

def portfolio(trades,slots,capital=10000.,compound=True,extra_cost_bps=0.):
    """Cash, 1x, no overlapping same symbol. Realized equity (not MTM); conservative time occupancy."""
    if slots not in range(1,11) or not np.isfinite([capital,extra_cost_bps]).all() or capital<=0 or extra_cost_bps<0:raise ValueError('Invalid portfolio inputs')
    t=trades.copy()
    if t.duplicated(['side','event_id']).any() or not (t.signal_ms<=t.entry_ms).all() or not (t.entry_ms<t.exit_ms).all() or not np.isfinite(t[['priority','net_pct']].to_numpy()).all():raise ValueError('Invalid/duplicate trades')
    t['net_pct']=t.net_pct-extra_cost_bps/100
    if (t.net_pct<-100).any():raise ValueError('Loss beyond 1x capital; liquidation model required')
    cash=float(capital);active=[];taken=[];omitted=[];ledger=[];peak=cash;dd=0.
    def settle(time):
        nonlocal cash,active,peak,dd
        due=sorted([x for x in active if x['exit_ms']<=time],key=lambda x:(x['exit_ms'],x['symbol'],x['event_id']))
        # Settle all positions with the same time together; do not manufacture an
        # intratimestamp drawdown by choosing an arbitrary settlement order.
        from itertools import groupby
        for stamp,group in groupby(due,key=lambda x:x['exit_ms']):
            batch=list(group)
            for x in batch:
                cash+=x['notional']*(1+x['net_pct']/100);active.remove(x)
            eq=cash+sum(y['notional'] for y in active);peak=max(peak,eq);dd=min(dd,100*(eq/peak-1))
            for x in batch:ledger.append(dict(time_ms=stamp,equity_book=eq,cash=cash,pnl=x['notional']*x['net_pct']/100,event_id=x['event_id'],side=x['side'],symbol=x['symbol']))
    for x in t.sort_values(['entry_ms','priority','symbol','side','event_id'],ascending=[True,False,True,True,True]).to_dict('records'):
        settle(x['entry_ms']);eq=cash+sum(y['notional'] for y in active);n=min(cash,(eq if compound else capital)/slots)
        reason='SAME_SYMBOL' if any(y['symbol']==x['symbol'] for y in active) else 'SLOTS' if len(active)>=slots else 'NO_CASH' if n<=0 else None
        if reason:omitted.append(dict(x,omission=reason));continue
        x=dict(x,notional=n);cash-=n;active.append(x);taken.append(x)
    settle(float('inf'));l=pd.DataFrame(ledger,columns=['time_ms','equity_book','cash','pnl','event_id','side','symbol']);gain=l.pnl.clip(lower=0).sum();loss=-l.pnl.clip(upper=0).sum()
    return dict(slots=slots,executed=len(taken),omitted=len(omitted),end_equity=cash,return_pct=100*(cash/capital-1),book_drawdown_pct=dd,profit_factor=gain/loss if loss else np.inf if gain else np.nan),pd.DataFrame(taken),pd.DataFrame(omitted),l

def portfolio_inputs(chosen,intervals):
    # Only one compatible reference per side/window. A mixed portfolio needs identical date coverage.
    sets={};universes={};rules_by_side={};parts=[];configs=set();policies=set()
    for p,m,i,rule in chosen:
        side=m['side'];span=(m['start_ms'],m['end_ms']);sets.setdefault(side,[]).append(span);universes.setdefault(side,set()).add(tuple(m['symbols']));rules_by_side.setdefault(side,set()).add(rule)
        if m['resolution_min']!=1 or m['phase']!='COMPLETE' or m['parent_sha256']!=digest(i['path']):raise ValueError('Invalid 1m matrix parent')
        if digest(m['prepared'])!=m['prepared_sha256'] or manifest(m['prepared']).get('phase')!='COMPLETE':raise ValueError('Minute parent no longer valid')
        configs.add((m['mode'],m['ref_h'],m['tp'],m['sl'],m['fee_bps'],m['slip_bps'],m['population'],m['cooldown']))
        policies.add(manifest(m['prepared'])['plan'].get('reconciliation_policy','LEGACY'))
        z=checked(p,m,'reference_trades.csv.gz');z=z[z.rule==rule].copy();q=checked(p,m,'matrix.csv');q=q[(q.rule==rule)&(q.horizon_min==m['ref_h'])&(q.tp_pct==m['tp'])&(q.sl_pct==m['sl'])]
        if len(q)!=1 or int(q.evaluable.iloc[0])!=len(z) or not z.signal_ms.between(span[0],span[1]-1).all() or (len(z) and not np.isclose(z.net_pct.mean(),q.mean_pct.iloc[0],atol=1e-10)):raise ValueError('Reference trade reconciliation')
        if not z.empty and (z.side!=side).any():raise ValueError('Wrong trade direction')
        parts.append(z)
    if len(configs)!=1 or len(policies)!=1 or any(len(x)!=1 for x in universes.values()) or any(len(x)!=1 for x in rules_by_side.values()):raise ValueError('Portfolio requires same entry mode, TP/SL/TE, costs, population, cooldown, audit policy and same universe across periods')
    if any(sorted(x)!=sorted(intervals) for x in sets.values()):raise ValueError('Portfolio date coverage incomplete or different between directions')
    if len({next(iter(x)) for x in universes.values()})!=1:raise ValueError('LONG and SHORT universes differ')
    # Separate historical windows have independently applied cooldown. Reject adjacent windows
    # rather than silently double-enter near their boundary; use a continuous parent for that case.
    for (_,b),(c,_) in zip(sorted(intervals),sorted(intervals)[1:]):
        if c-b<49*3600000:raise ValueError('Adjacent/nearby parent windows need continuous-parent replay for cooldown and POST; use a single combined parent')
    return pd.concat(parts,ignore_index=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--rules',nargs='+');p.add_argument('--prepared');p.add_argument('--mode',choices=['CONFIRM','RETEST'],default='CONFIRM');p.add_argument('--population',choices=['ALL','UNSEEN_SYMBOLS'],default='UNSEEN_SYMBOLS');p.add_argument('--cooldown',type=int,choices=[-1,0,60,120,240],default=120);p.add_argument('--horizons',type=int,nargs='+');p.add_argument('--ref-h',type=int,default=120);p.add_argument('--tp',type=float,default=4.75);p.add_argument('--sl',type=float,default=4.25);p.add_argument('--fee',type=float,default=4.);p.add_argument('--slip',type=float,default=1.);p.add_argument('--stress',type=float,default=10.);run(p.parse_args())
if __name__=='__main__':main()

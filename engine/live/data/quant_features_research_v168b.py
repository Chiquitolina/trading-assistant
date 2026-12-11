"""V1.6.8-B: offline threshold research, discovery-only selection, frozen check."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data.quant_features_intelligence_v168 import NUMERIC, BINARY, ID, sha
from engine.live.data.quant_features_execution_v164 import Executions, entry_orders, ORDERS, at_horizon

VERSION = 'UQ_FEATURE_RESEARCH_V168_B'
FEATURES = dict(NUMERIC, **{k:'pattern' for k in BINARY})
FIXED = {
    'baseline': [],
    'volume': [('h2_vs_h1_volume','>=',1.)],
    'valley_delta': [('valley_delta_pct','>',0.)],
    'volume_valley_delta': [('h2_vs_h1_volume','>=',1.),('valley_delta_pct','>',0.)],
    'delta_div': [('p_delta_div','==',1.)],
    'footprint_edge': [('p_footprint_edge_div','==',1.)],
}

def values(frame, col):
    if col not in FEATURES: raise ValueError(f'Non-PRE feature: {col}')
    v = pd.to_numeric(frame[col], errors='coerce').replace([np.inf,-np.inf],np.nan) if col in frame else pd.Series(np.nan,index=frame.index)
    return v.where(v.isin([0,1])) if col in BINARY else v


def mask(frame, rule):
    m = np.ones(len(frame),dtype=bool); known=m.copy()
    for col, op, v in rule:
        x=values(frame,col); known &= x.notna().to_numpy()
        if op=='>=': y=x.ge(v)
        elif op=='<': y=x.lt(v)
        elif op=='>': y=x.gt(v)
        elif op=='==': y=x.eq(v)
        elif op=='interval': y=x.ge(v[0]) & x.lt(v[1])
        else: raise ValueError(op)
        m &= y.fillna(False).to_numpy()
    return m & known,known


def key(rule):
    return json.dumps(sorted(rule,key=lambda x:(x[0],x[1],str(x[2]))),separators=(',',':'))


def load_a(root,horizon):
    s=json.loads((root/'summary.json').read_text())
    if s['version']!='UQ_FEATURE_INTELLIGENCE_V168_A' or s['phase']!='COMPLETE' or (root/'RUNNING').exists(): raise ValueError('Incomplete A')
    for name,digest in s['file_hashes'].items():
        if Path(name).name!=name or sha(root/name)!=digest: raise ValueError('Hash mismatch: '+name)
    name=f'signals_{horizon}m.csv.gz'
    if name not in s['file_hashes']: raise ValueError('Horizon not in A manifest')
    f=pd.read_csv(root/name,dtype={'pair_id':str})
    required=set(ID+['neto_pct','capital_libre_ms','resultado','tf'])
    if not required<=set(f) or f[ID].isna().any().any() or f.duplicated(['symbol','pair_id','close_ms']).any(): raise ValueError('Invalid identities')
    if not set(f.periodo)=={'dev','check'} or (f.entry_ms<f.close_ms).any(): raise ValueError('Invalid periods or timestamps')
    if f.loc[f.periodo.eq('dev'),'capital_libre_ms'].max()>f.loc[f.periodo.eq('check'),'entry_ms'].min(): raise ValueError('Overlapping split executions')
    if len(f)!=s['evaluated']: raise ValueError('Count mismatch')
    Executions(f)
    return s,f


def account(f,slots):
    f=f.reset_index(drop=True)
    if f.empty:
        return dict(operaciones=0,retorno_cuenta_pct=0.,drawdown_cierres_pct=0.,positivos_pct=np.nan),pd.Series(dtype=float)
    o=entry_orders(f,[ORDERS[2]])[ORDERS[2]]
    m,ledger=Executions(f).account(o,slots,True,detail=True)
    days=pd.to_datetime(f.capital_libre_ms,unit='ms',utc=True).dt.floor('D')
    pnl=ledger.aporte_neto.reindex(f.index).groupby(days).sum()
    return m,pnl


def stats(f,rule,slots,min_group,min_days,baseline=None):
    m,k=mask(f,rule); g=f.loc[m]; other=f.loc[k&~m]
    a,pnl=account(g,slots)
    y=g.neto_pct; z=other.neto_pct
    days=int(pd.to_datetime(g.entry_ms,unit='ms',utc=True).dt.floor('D').nunique())
    # Require both sides, coverage and realized trades; small-sample research is never promoted.
    eligible=(len(g)>=min_group and len(other)>=min_group and a['operaciones']>=min_group and days>=min_days and k.mean()>=.8)
    if baseline is None: baseline=account(f,slots)[0]
    return dict(n=len(f),selected=len(g),known=int(k.sum()),unknown=int((~k).sum()),rejected_known=len(other),days=days,signal_mean=y.mean(),signal_win_pct=100*y.gt(0).mean() if len(g) else np.nan,complement_mean=z.mean(),lift_mean=y.mean()-z.mean(),delta_account=a['retorno_cuenta_pct']-baseline['retorno_cuenta_pct'],eligible=bool(eligible),**a)


def singles(dev):
    """Thresholds are constructed from DEV PRE values only, never CHECK."""
    for col in FEATURES:
        x=values(dev,col).dropna()
        if x.nunique()<2: continue
        if col in BINARY:
            for v in (0.,1.): yield [(col,'==',v)]
            continue
        qs=sorted(set(float(t) for t in x.quantile([.2,.35,.5,.65,.8])))
        for t in qs:
            yield [(col,'>=',t)];yield [(col,'<',t)]
        for lo,hi in zip(qs,qs[1:]):
            if lo<hi: yield [(col,'interval',(lo,hi))]


def dictionary():
    rows=[]
    for c,f in FEATURES.items():
        alias=c;formula='No auditada individualmente; consultar implementación fuente';unit='NO_VERIFICADA';source='V1/V1.2/V1.3/V1.4/V1.6 (según familia)'
        if c=='h2_vs_h1_volume': formula='quote_volume(H2) / quote_volume(H1)';unit='ratio';source='quant_features_volume_v13.py'
        elif c in ('rsi_h1','rsi_h2','delta_rsi'): formula={'rsi_h1':'RSI6 H1','rsi_h2':'RSI6 H2','delta_rsi':'RSI6 H1 - H2 para SHORT; H2 - H1 para LONG'}[c];unit='puntos RSI';source='quant_features_v1.py'
        elif c in ('base_delta_pct','h1_delta_pct','valley_delta_pct','h2_delta_pct'): formula='100 * (buy_quote - sell_quote) / (buy_quote + sell_quote) de la vela ancla';unit='%';source='quant_features_orderflow_v14.py'
        elif c.startswith('cvd_progress_pct_'): alias=c.replace('cvd_progress','aligned_price_progress');formula='sg * 100 * (close final / close mitad - 1), sg=+1 SHORT, -1 LONG';unit='% precio';source='quant_features_confluence_v16.py'
        elif c.startswith('efficiency_'): formula='10 * aligned_price_progress_pct / aligned_delta_pct si aligned_delta_pct >= 1';unit='ratio escalado';source='quant_features_confluence_v16.py'
        elif c.startswith('aligned_delta_pct_'): formula='sg * 100 * sum(delta_quote segunda mitad) / sum(quote segunda mitad), sg=+1 SHORT, -1 LONG';unit='%';source='quant_features_confluence_v16.py'
        elif c.startswith('cvd_prior_pivots_'): alias=c.replace('cvd_prior_pivots','prior_price_pivots');formula='max(0, número de pivotes de PRECIO confirmados - 1)';unit='conteo';source='quant_features_confluence_v16.py'
        elif c=='cvd_h2_minus_h1': formula='sum(delta_quote), desde vela posterior a H1 hasta H2 inclusive';unit='quote';source='quant_features_orderflow_v14.py'
        elif c in BINARY: unit='0/1/UNKNOWN';formula='Indicador PRE; definición exacta en fuente, no auditada aquí';source='quant_features_confluence_v16.py / quant_features_orderflow_v14.py'
        rows.append(dict(feature=c,family=f,alias=alias,formula=formula,unit=unit,source=source,kind='binary' if c in BINARY else 'numeric'))
    return pd.DataFrame(rows)


def research(f,slots,min_group,min_days,top,interaction_pool):
    dev=f[f.periodo.eq('dev')]; check=f[f.periodo.eq('check')]
    baseline=account(dev,slots)[0]; rules={}; rows=[]
    def add(rule,kind):
        k=key(rule)
        if k in rules: return
        rid='r_'+hashlib.sha256(k.encode()).hexdigest()[:16]
        rules[k]=(rid,rule)
        row=stats(dev,rule,slots,min_group,min_days,baseline)
        rows.append(dict(rule_id=rid,kind=kind,rule=k,**row))
    # Predeclared retrospective hypotheses are always reported separately, not selected by CHECK.
    fixed=[]
    for name,r in FIXED.items():
        if all(c in f for c,_,_ in r):
            fixed.append((name,r))
    # Search only when a supported group and complement could exist.
    if len(dev)>=2*min_group:
        for r in singles(dev): add(r,'single')
        ranked=sorted((r for r in rows if r['eligible'] and r['delta_account']>0 and r['lift_mean']>0),key=lambda r:(-r['delta_account'],r['rule_id']))
        pool=[]; seen=set()
        for r in ranked:
            rule=json.loads(r['rule']); col=rule[0][0]
            if col not in seen: pool.append(rule);seen.add(col)
            if len(pool)>=interaction_pool: break
        for a,b in itertools.combinations(pool,2):
            if FEATURES[a[0][0]]!=FEATURES[b[0][0]]: add(a+b,'interaction')
    rank=sorted((r for r in rows if r['eligible'] and r['delta_account']>0 and r['lift_mean']>0),key=lambda r:(-r['delta_account'],r['rule_id']))
    frozen=fixed+[(r['rule_id'],json.loads(r['rule'])) for r in rank[:top]]
    result=[]
    for name,rule in frozen:
        for period,g in [('dev',dev),('check',check)]:
            result.append(dict(name=name,rule=key(rule),periodo=period,**stats(g,rule,slots,min_group,min_days)))
    return pd.DataFrame(rows,columns=None if rows else ['rule_id','kind','rule','eligible']),pd.DataFrame(result),frozen


def redundancy(dev):
    x=pd.DataFrame({c:values(dev,c) for c in FEATURES if c in dev})
    corr=x.corr(method='spearman',min_periods=20); rows=[]
    for i,c in enumerate(corr):
        for d in corr.columns[i+1:]:
            r=corr.loc[c,d]
            if np.isfinite(r) and abs(r)>=.9:
                rows.append(dict(feature_a=c,feature_b=d,rho=r,n=int((x[c].notna()&x[d].notna()).sum())))
    return pd.DataFrame(rows,columns=['feature_a','feature_b','rho','n'])


def matrix(a,f,root,out,step,horizons,slots,min_group,min_days):
    """Full exit grid on DEV for fixed hypotheses; CHECK only fixed exit and one DEV winner per rule.
    Rebuild common horizon from frozen native dataset. No CHECK sweep/ranking.
    """
    from engine.live.data.quant_features_tp_sl_v163 import prepare,execute
    from dataclasses import replace
    from engine.live.data.rsi_market_history_v351 import load_symbol
    from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
    src=Path(a['source']);pr=Path(a['parent'])
    if sha(src/'summary.json')!=a['source_sha256'] or sha(pr/'summary.json')!=a['parent_sha256']: raise ValueError('Source manifest changed')
    m=json.loads((src/'summary.json').read_text());p=json.loads((pr/'summary.json').read_text());ds=Path(p['dataset']);plan=json.loads((ds/'plan.json').read_text())
    if hashlib.sha256(json.dumps([plan,p['source_hashes']],sort_keys=True).encode()).hexdigest()!=p['dataset_sha256']: raise ValueError('Dataset plan mismatch')
    def load(s):
        grid,meta=load_symbol(ds,plan,s)
        if meta['sha256']!=p['source_hashes'][s]: raise ValueError('Dataset symbol changed '+s)
        return grid,plan['origin_ms'],valid_ohlcv(grid)
    cfg=a['config']; hs=sorted(set(horizons+[int(root)])); levels=np.unique(np.r_[np.round(np.arange(step,5+step/2,step),6),cfg['tp'],cfg['sl']]); h=max(hs)
    paths=prepare(f[ID],h,levels,load,dict(dev=min(m['end_ms'],p['development_end_ms']),check=min(m['end_ms'],p['end_ms'])),hs)
    paths.excluded.to_csv(out/'matrix_exclusions.csv',index=False)
    if paths.cases.empty: raise ValueError('No common horizon cases')
    features=paths.cases[ID].merge(f[ID+[c for c in FEATURES if c in f]],on=ID,validate='one_to_one',how='left',sort=False)
    # Use original cohort and two prespecified hypotheses only; not selected using CHECK.
    selected={k:mask(features,FIXED[k]) for k in ('baseline','volume','volume_valley_delta') if all(c in features for c,_,_ in FIXED[k])}
    dev=features.periodo.eq('dev').to_numpy(); check=~dev
    original=(float(cfg['tp']),float(cfg['sl']),int(root)); rows=[]; winners={}; checkrows=[]
    grid=np.round(np.arange(step,5+step/2,step),6).tolist(); level_list=levels.tolist()
    def replay(window,tp,sl):
        if tp==sl==0.:
            w=replace(window,target_minute=np.full_like(window.target_minute,window.horizon),stop_minute=np.full_like(window.stop_minute,window.horizon),target_at_open=np.zeros_like(window.target_at_open),stop_at_open=np.zeros_like(window.stop_at_open))
            return execute(w,0,0,cfg['fee'],cfg['slip'],detail=True)
        return execute(window,level_list.index(tp),level_list.index(sl),cfg['fee'],cfg['slip'],detail=True)
    for t in hs:
        window=at_horizon(paths,t)
        for tp,sl in itertools.chain(itertools.product(grid,repeat=2),[(0.,0.)]):
            trades=replay(window,tp,sl)
            for name,(sel,known) in selected.items():
                g=trades.loc[sel&dev]; metrics,_=account(g,slots)
                days=pd.to_datetime(g.entry_ms,unit='ms',utc=True).dt.floor('D').nunique()
                ok=metrics['operaciones']>=min_group and days>=min_days and (name=='baseline' or int((dev&known&~sel).sum())>=min_group and known[dev].mean()>=.8)
                row=dict(name=name,exit_mode='TIME_ONLY' if tp==sl==0 else 'BRACKETS',tp=tp,sl=sl,exit_min=t,eligible=bool(ok),days=days,**metrics);rows.append(row)
                if ok and metrics['retorno_cuenta_pct']>0 and (name not in winners or metrics['retorno_cuenta_pct']>winners[name]['retorno_cuenta_pct']): winners[name]=row
        print(f'UQ168B matrix DEV horizon={t}',flush=True)
    pd.DataFrame(rows).to_csv(out/'matrix_dev.csv',index=False)
    for name,(sel,known) in selected.items():
        configs=[('fixed',*original)]
        if name in winners:
            w=winners[name];configs.append(('dev_selected',w['tp'],w['sl'],w['exit_min']))
        for label,tp,sl,t in configs:
            trades=replay(at_horizon(paths,t),tp,sl)
            for period,ix in [('dev',dev),('check',check)]:
                metrics,_=account(trades.loc[sel&ix],slots);checkrows.append(dict(name=name,selection=label,periodo=period,exit_mode='TIME_ONLY' if tp==sl==0 else 'BRACKETS',tp=tp,sl=sl,exit_min=t,**metrics))
    pd.DataFrame(checkrows).to_csv(out/'matrix_frozen.csv',index=False)
    return dict(common_cases=len(features),excluded=len(paths.excluded),matrix_rows=len(rows),dev_winners=len(winners),step=step,horizons=hs)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--a-run',required=True);p.add_argument('--out',required=True);p.add_argument('--horizon',type=int,default=30);p.add_argument('--slots',type=int,default=1);p.add_argument('--min-group',type=int,default=20);p.add_argument('--min-days',type=int,default=5);p.add_argument('--top',type=int,default=5);p.add_argument('--interaction-pool',type=int,default=12);p.add_argument('--matrix',action='store_true');p.add_argument('--step',type=float,choices=[.1,.25,.5],default=.25);p.add_argument('--horizons',nargs='+',type=int,default=[1,3,5,10,15,20,30,45,60,90,120]);args=p.parse_args()
    if not(1<=args.slots<=10 and args.min_group>=5 and args.min_days>=2 and 0<=args.top<=20 and 2<=args.interaction_pool<=30 and all(1<=h<=120 for h in args.horizons)):p.error('Invalid settings')
    root=Path(args.a_run).resolve();out=Path(args.out).resolve()
    if root==out or root in out.parents or out in root.parents:raise ValueError('Overlapping output')
    a,f=load_a(root,args.horizon); manifest_hash=sha(root/'summary.json')
    for k in ('source','parent'):
        if k in a:
            src=Path(a[k]).resolve()
            if src==out or src in out.parents or out in src.parents:raise ValueError('Overlapping native source')
    out.mkdir(parents=True,exist_ok=False);(out/'RUNNING').touch()
    print('UQ168B cases',len(f),'DEV',sum(f.periodo.eq('dev')),'CHECK',sum(f.periodo.eq('check')),flush=True)
    d,res,frozen=research(f,args.slots,args.min_group,args.min_days,args.top,args.interaction_pool)
    d.to_csv(out/'discovery_rules.csv',index=False);res.to_csv(out/'frozen_comparison.csv',index=False);dictionary().to_csv(out/'feature_dictionary.csv',index=False);redundancy(f[f.periodo.eq('dev')]).to_csv(out/'redundancy_dev.csv',index=False)
    daily=[]
    for name,rule in frozen:
        for period,g in f.groupby('periodo'):
            ix,_=mask(g,rule);_,pnl=account(g.loc[ix],args.slots);_,base_pnl=account(g,args.slots)
            for day in pnl.index.union(base_pnl.index):
                v=float(pnl.get(day,0.));b=float(base_pnl.get(day,0.));daily.append(dict(name=name,periodo=period,utc_day=str(day.date()),pnl=v,baseline_pnl=b,delta_pnl=v-b))
    pd.DataFrame(daily).to_csv(out/'daily_pnl.csv',index=False)
    (out/'frozen_rules.json').write_text(json.dumps([dict(name=n,rule=r) for n,r in frozen],indent=2))
    sr=[]
    for name,rule in frozen:
        for period,g in f.groupby('periodo'):
            for s in range(1,11):
                ix,_=mask(g,rule);met,_=account(g.loc[ix],s);sr.append(dict(name=name,periodo=period,slots=s,**met))
    pd.DataFrame(sr).to_csv(out/'slot_sensitivity.csv',index=False)
    extra=matrix(a,f,args.horizon,out,args.step,args.horizons,args.slots,args.min_group,args.min_days) if args.matrix else None
    if sha(root/'summary.json')!=manifest_hash:raise ValueError('A changed')
    report=dict(version=VERSION,phase='COMPLETE',mode='REUSED_NOVEMBER_EXPLORATORY',source=str(root),source_sha256=manifest_hash,config=vars(args),dev=int(f.periodo.eq('dev').sum()),check=int(f.periodo.eq('check').sum()),rules_tested=len(d),frozen=len(frozen),auto_frozen=sum(n.startswith('r_') for n,_ in frozen),matrix=extra,notes=['CHECK previously inspected; not independent OOS','Minimum counts and DEV-only search are safeguards, not formal multiple-testing correction','Slot sensitivity descriptive; never rank by CHECK','Feature dictionary partial: unaudited definitions marked','No funding; OHLC replay and drawdown at closes only','No live execution, rank selection, Room or UI'],file_hashes={x.name:sha(x) for x in out.iterdir() if x.is_file() and x.name!='RUNNING'})
    (out/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False));(out/'RUNNING').unlink();print('UQ168B_COMPLETE',flush=True)

if __name__=='__main__': main()

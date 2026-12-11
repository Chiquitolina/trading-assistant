"""UQ V1.6.8-C: historical context enrichment, ablation and exploratory research.
Context and structure, no live services or new OOS claims.
"""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_intelligence_v168 import ID,sha
from engine.live.data.quant_features_research_v168b import load_a,account
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.quant_context_history_v1 import build_context,FEATURES as CONTEXT_FEATURES
from engine.live.data.quant_structure_history_v1 import build_structure,FEATURES as STRUCTURE_FEATURES
FEATURES={**CONTEXT_FEATURES,**STRUCTURE_FEATURES}
VERSION='UQ_CONTEXT_STRUCTURE_V168_C'


def ablation_masks(f):
    r=pd.to_numeric(f.rsi_h1,errors='coerce'); d=pd.to_numeric(f.delta_rsi,errors='coerce'); p=pd.to_numeric(f.p_exhaustion_24,errors='coerce')
    known=r.notna()&d.notna()&p.isin([0,1]); checks=[p.eq(1),r.gt(10)&r.le(15),d.between(3,10)]
    names=['exhaustion','rsi_h1','delta_rsi']
    for bits in itertools.product((0,1),repeat=3):
        selected=known.copy()
        for bit,check in zip(bits,checks):
            if bit:selected &= check
        yield '+'.join(n for n,b in zip(names,bits) if b) or 'baseline_common',selected,known


def metrics(g,slots):
    a,_=account(g,slots)
    return dict(signals=len(g),mean_signal_net=g.neto_pct.mean(),signal_win_pct=100*g.neto_pct.gt(0).mean() if len(g) else np.nan,days=pd.to_datetime(g.entry_ms,unit='ms',utc=True).dt.floor('D').nunique(),**a)


def ablation(f,slots):
    rows=[]
    for period,g in f.groupby('periodo'):
        rows.append(dict(periodo=period,rule='baseline_all',unknown=0,**metrics(g,slots)))
        for name,sel,known in ablation_masks(g):rows.append(dict(periodo=period,rule=name,unknown=int((~known).sum()),**metrics(g.loc[sel],slots)))
    return pd.DataFrame(rows)


def rulemask(f,rule):
    c,op,v=rule
    if c not in FEATURES:raise ValueError('Not a context PRE feature')
    x=pd.to_numeric(f[c],errors='coerce').replace([np.inf,-np.inf],np.nan)
    known=x.notna(); return (x.ge(v) if op=='>=' else x.lt(v))&known,known


def context_rules(dev):
    """Small fixed threshold grid; no CHECK-driven cutoffs."""
    cols={
      'ctx_market_breadth_15m':[30,50,70], 'ctx_market_breadth_60m':[30,50,70], 'ctx_market_breadth_240m':[30,50,70],
      'ctx_btc_rolling_return_15m':[-.5,0,.5], 'ctx_btc_rolling_return_60m':[-1,0,1],
      'ctx_relative_btc_15m':[0], 'ctx_relative_market_15m':[0], 'ctx_btc_correlation_5m':[.2,.6],
      'ctx_btc_residual_move_pct_5m':[0], 'ctx_symbol_rsi6_15m':[20,50,80], 'ctx_symbol_rsi14_60m':[30,50,70],
      'ctx_btc_rsi14_60m':[30,50,70], 'ctx_regime_relative_volume_4h':[1], 'ctx_regime_return_rank_pct_4h':[25,75],
    }
    for tf in (3,5,15,30,60,240):
        pre=f'str_{"hll" if tf==30 else "proxy"}_{tf}m_'
        cols[pre+'room_fav_pct']=[.25,.5,1.]
        cols[pre+'room_ratio']=[1,2]
        cols[pre+'inside_count']=[1]
        if tf!=30:cols[pre+'swing_trend']=[0,1]
    cols['str_hll_30m_near_defenses']=[1,2]
    for c,levels in cols.items():
        for v in levels:
            for op in ('>=','<'):yield c,op,v


def discover(f,slots,min_group,min_days,top):
    dev=f[f.periodo.eq('dev')]; check=f[f.periodo.eq('check')]; base=metrics(dev,slots); rows=[]
    for rule in context_rules(dev):
        sel,known=rulemask(dev,rule); g=dev.loc[sel]; complement=dev.loc[known&~sel]; m=metrics(g,slots)
        eligible=(len(g)>=min_group and len(complement)>=min_group and m['operaciones']>=min_group and m['days']>=min_days and known.mean()>=.8)
        rows.append(dict(feature=rule[0],operator=rule[1],threshold=rule[2],known=int(known.sum()),complement=len(complement),eligible=bool(eligible),lift_mean=m['mean_signal_net']-complement.neto_pct.mean(),delta_account=m['retorno_cuenta_pct']-base['retorno_cuenta_pct'],**m))
    d=pd.DataFrame(rows); rank=d[d.eligible&d.lift_mean.gt(0)&d.delta_account.gt(0)].sort_values(['delta_account','feature','operator','threshold'],ascending=[False,True,True,True]); frozen=[]; seen=set()
    for r in rank.itertuples():
        if len(frozen)>=top:break
        if r.feature in seen:continue
        seen.add(r.feature);frozen.append((r.feature,r.operator,float(r.threshold)))
    res=[]
    for name,rule in [('baseline',None)]+[(f'ctx_{i+1}',r) for i,r in enumerate(frozen)]:
        for period,g in [('dev',dev),('check',check)]:
            sel,known=rulemask(g,rule) if rule else (pd.Series(True,index=g.index),pd.Series(True,index=g.index))
            res.append(dict(name=name,rule=json.dumps(rule),periodo=period,known=int(known.sum()),unknown=int((~known).sum()),**metrics(g.loc[sel],slots)))
    return d,pd.DataFrame(res),frozen


def cohorts(f,slots):
    rows=[]
    for period,g in f.groupby('periodo'):
        for name in ['market_alignment_15m','btc_velocity_state','btc_trade_alignment','btc_direction_alignment']:
            for val,h in g.groupby(name,dropna=False):rows.append(dict(periodo=period,dimension=name,value=val,**metrics(h,slots)))
        for (a,b),h in g.groupby(['market_alignment_15m','btc_velocity_state'],dropna=False):rows.append(dict(periodo=period,dimension='market_alignment_x_btc_velocity',value=f'{a}|{b}',**metrics(h,slots)))
    return pd.DataFrame(rows)


def cross_cohorts(f,slots):
    """Fixed descriptive context x structure bins; UNKNOWN explicit, no selection."""
    rows=[]
    for period,g in f.groupby('periodo'):
        for tf in (3,5,15,30,60,240):
            pre=f'str_{"hll" if tf==30 else "proxy"}_{tf}m_'
            room=g[pre+'room_fav_pct']; inside=g[pre+'inside_count']
            rb=pd.cut(room,[-np.inf,.25,.5,1,np.inf],right=False).astype(object).fillna('UNKNOWN_OR_NO_OBSTACLE')
            ib=pd.Series(np.where(inside.isna(),'UNKNOWN',np.where(inside.gt(0),'INSIDE','OUTSIDE')),index=g.index)
            for dimension,groups in [('market_alignment_x_room',rb),('market_alignment_x_zone',ib)]:
                for (a,b),h in g.groupby([g.market_alignment_15m,groups],dropna=False):
                    rows.append(dict(periodo=period,tf=tf,dimension=dimension,market_alignment=a,structural_bin=str(b),**metrics(h,slots)))
    return pd.DataFrame(rows)

def run(args):
    root=Path(args.a_run).resolve();out=Path(args.out).resolve(); a,f=load_a(root,args.horizon); ah=sha(root/'summary.json')
    src=Path(a['source']).resolve();pr=Path(a['parent']).resolve()
    if sha(src/'summary.json')!=a['source_sha256'] or sha(pr/'summary.json')!=a['parent_sha256']:raise ValueError('Source changed')
    m=json.loads((src/'summary.json').read_text());p=json.loads((pr/'summary.json').read_text());ds=Path(p['dataset']).resolve();plan=json.loads((ds/'plan.json').read_text());hashes=p['source_hashes']
    dh=hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()
    if dh!=p['dataset_sha256'] or dh!=m['dataset_sha256']:raise ValueError('Dataset identity changed')
    for path in (root,src,pr,ds):
        if path==out or path in out.parents or out in path.parents:raise ValueError('Output overlaps source')
    universe=plan.get('symbols',list(hashes))
    if set(universe)!=set(hashes):raise ValueError('Universe differs from frozen parent')
    if f.close_ms.min()<plan['origin_ms'] or f.close_ms.max()>plan['end_ms']:raise ValueError('Signals outside dataset')
    def load(s):
        grid,meta=load_symbol(ds,plan,s)
        if meta['sha256']!=hashes[s]:raise ValueError('Source hash changed: '+s)
        return grid
    out.mkdir(parents=True,exist_ok=False); (out/'RUNNING').touch()
    print(f'UQ168C signals={len(f)} universe={len(universe)}',flush=True)
    ctx=build_context(f[ID],universe,plan['origin_ms'],load,args.min_coverage)
    if len(ctx)!=len(f) or not ctx.index.equals(f.index) or not ctx.context_asof_ms.eq(f.close_ms).all():raise ValueError('Context identity mismatch')
    structure=build_structure(f[ID],plan['origin_ms'],load)
    if not structure.structure_asof_ms.eq(f.close_ms).all():raise ValueError('Structure identity mismatch')
    enriched=pd.concat([f,ctx,structure],axis=1); enriched.to_csv(out/'signals_context.csv.gz',index=False,compression='gzip')
    pd.DataFrame([dict(feature=c,**d) for c,d in FEATURES.items()]).to_csv(out/'context_dictionary.csv',index=False)
    coverage=[]
    for period,g in enriched.groupby('periodo'):
        for c in FEATURES:coverage.append(dict(periodo=period,feature=c,known=int(g[c].notna().sum()),total=len(g),coverage_pct=100*g[c].notna().mean()))
    pd.DataFrame(coverage).to_csv(out/'context_coverage.csv',index=False)
    ablation(enriched,args.slots).to_csv(out/'filter_ablation.csv',index=False)
    cohorts(enriched,args.slots).to_csv(out/'regime_cohorts.csv',index=False)
    cross_cohorts(enriched,args.slots).to_csv(out/'context_structure_cohorts.csv',index=False)
    d,res,frozen=discover(enriched,args.slots,args.min_group,args.min_days,args.top)
    d.to_csv(out/'context_discovery_dev.csv',index=False);res.to_csv(out/'context_frozen_comparison.csv',index=False)
    (out/'frozen_context_rules.json').write_text(json.dumps(frozen,indent=2))
    # Fixed original hypothesis on known population, and its contextual cohorts.
    original=list(ablation_masks(enriched))[-1][1]; cohorts(enriched.loc[original],args.slots).to_csv(out/'original_regime_cohorts.csv',index=False)
    cross_cohorts(enriched.loc[original],args.slots).to_csv(out/'original_context_structure_cohorts.csv',index=False)
    exhaust=enriched.loc[pd.to_numeric(enriched.p_exhaustion_24,errors='coerce').eq(1)]
    cross_cohorts(exhaust,args.slots).to_csv(out/'exhaustion_context_structure_cohorts.csv',index=False)
    if sha(root/'summary.json')!=ah or sha(src/'summary.json')!=a['source_sha256'] or sha(pr/'summary.json')!=a['parent_sha256']:raise ValueError('Source manifest changed during run')
    import engine.live.data.quant_context_history_v1 as provider
    import reaction_lab_btc_velocity_reference as velocity
    import reaction_lab_btc_correlation_reference as corr
    import reaction_lab_context as reaction
    from dashboard.analytics import candidate_v1_market_regime as regime
    import engine.live.data.rsi_pump_divergence_v2 as rsi
    import engine.live.data.quant_structure_history_v1 as structure_provider
    import horizontal_level_lifecycle_v21 as hll
    code={Path(mod.__file__).name:sha(Path(mod.__file__)) for mod in (provider,velocity,corr,reaction,regime,rsi,structure_provider,hll)};code[Path(__file__).name]=sha(Path(__file__))
    report=dict(version=VERSION,phase='COMPLETE',mode='REUSED_NOVEMBER_EXPLORATORY',source=str(root),source_sha256=ah,dataset=str(ds),dataset_sha256=dh,universe=universe,config=vars(args),signals=len(f),dev=int(f.periodo.eq('dev').sum()),check=int(f.periodo.eq('check').sum()),context_features=len(FEATURES),rules_tested=len(d),frozen=len(frozen),code_hashes=code,notes=['Context at close_ms, never entry_ms or outcome','Breadth fixed historical universe including own symbol and BTC; not point-in-time listing universe','Native 4h regime has 42 previous bars requirement; sectors omitted','RSI reconstructed with finite historical warmup; no parity claim for live seeds','Fixed single-variable context rules selected on DEV; no formal multiple testing correction','CHECK reused; no new OOS or validated strategy','HLL native 30m; other TFs double-pivot proxy, not native HLL; no native Reaction/Multi-Swing replay; no production changes','Uses A 30m replay outcomes, no new exit optimization'],file_hashes={x.name:sha(x) for x in out.iterdir() if x.is_file() and x.name!='RUNNING'})
    (out/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False));(out/'RUNNING').unlink();print('UQ168C_COMPLETE',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--a-run',required=True);p.add_argument('--out',required=True);p.add_argument('--horizon',type=int,default=30);p.add_argument('--slots',type=int,default=1);p.add_argument('--min-coverage',type=float,default=.8);p.add_argument('--min-group',type=int,default=20);p.add_argument('--min-days',type=int,default=5);p.add_argument('--top',type=int,default=5);a=p.parse_args()
    if not(0<a.min_coverage<=1 and 1<=a.slots<=10 and a.min_group>=5 and a.min_days>=2 and 0<=a.top<=20):p.error('Invalid parameters')
    run(a)

if __name__=='__main__':main()

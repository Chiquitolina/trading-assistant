"""UQ C.1: historical native HLL hierarchy/zones/behavior and evolving market context.
Read-only frozen inputs. Exploratory reused November; no live services or new fills.
"""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
import horizontal_level_lifecycle_v21 as lifecycle
import hll_hierarchical_levels_v1 as hierarchy
import hll_structural_zones_v2 as zones
import hll_structural_behavior_v22 as behavior
from engine.live.data.rsi_pump_divergence_v2 import aggregate, valid_ohlcv
from engine.live.data.rsi_market_history_v351 import load_symbol
from engine.live.data.quant_context_history_v1 import returns, cross_section, at, Bars
from engine.live.data.quant_features_research_v168b import load_a, account
from engine.live.data.quant_features_execution_v164 import Executions, entry_orders, ORDERS
from engine.live.data.quant_features_intelligence_v168 import ID, sha
from engine.live.data.quant_features_context_v168c import ablation_masks, metrics

VERSION='UQ_CONTEXT_STRUCTURE_V168_C1'
STEP=60000; TF=30*STEP; LAGS=(0,5,15,30,60); HORIZONS=(5,15,30,60)
CFG=lifecycle.Config(max_age_bars=2880,max_active_per_origin=35)
FEATURES={}
def feature(c,f,u,formula): FEATURES[c]=dict(family=f,unit=u,formula=formula)
for lag in LAGS:
    for h in HORIZONS:
        for name,unit in [('btc_return','%'),('breadth','%'),('median_return','%')]:
            feature(f'evo_{name}_{h}m_lag{lag}m','market_evolution',unit,f'{name} over exact trailing {h} closed 1m intervals as of signal minus {lag} minutes; breadth/median fixed universe')
for lag in LAGS[1:]:
    for h in HORIZONS:
        for name in ('btc_return','breadth','median_return'):
            feature(f'evo_{name}_change_{h}m_lag{lag}m','market_evolution','percentage points',f'current {name} minus {name} at lag {lag} minutes, same {h} minute window')
for name,unit,desc in [('active_levels','count','active native hierarchy lines'),('active_zones','count','fully active structural zones'),('inside_zones','count','fully active zones containing signal price'),('room_fav_pct','%','nearest separate fully active zone edge in trade direction'),('room_adv_pct','%','nearest separate fully active zone edge against trade direction'),('room_fav_atr','ATR','favorable distance / current closed 30m simple true-range ATR14'),('room_adv_atr','ATR','adverse distance / current closed 30m simple true-range ATR14'),('near_distance_pct','%','distance to nearest zone edge, zero inside'),('near_score','points','native fixed hierarchy score of leading member, not calibrated'),('near_members','count','native complete-link zone members'),('near_age_days','days','zone age at cutoff'),('near_defended','count','native V2.2 defended-only resolved episodes since birth'),('near_lost','count','native V2.2 lost-only resolved episodes since birth'),('near_pending','count','native V2.2 episodes with unresolved members'),('near_mixed','count','native V2.2 mixed resolution episodes'),('near_episodes','count','native V2.2 episodes since zone birth'),('near_tests_unique','count','native V2.2 distinct test bar counts by episode'),('near_defended_above','count','defended-only episodes tested from above'),('near_defended_below','count','defended-only episodes tested from below')]:
    feature('hllx_'+name,'native_hll_30m',unit,desc)


def evolution(events,universe,origin,load,min_coverage):
    """Exact rolling returns, not the most recent 15m calendar candle from C."""
    ts=events.close_ms.to_numpy(np.int64); query,inv=np.unique((ts[:,None]-np.array(LAGS)*STEP).ravel(),return_inverse=True)
    inv=inv.reshape(len(ts),len(LAGS)); btc={}; mats={h:np.full((len(universe),len(query)),np.nan) for h in HORIZONS}
    for k,s in enumerate(universe):
        a,e=aggregate(load(s),origin,1); b=Bars(a,e)
        for h in HORIZONS:
            mats[h][k]=at(b,query,returns(a[:,3],h))
            # at() must not carry a stale last close beyond the dataset.
            mats[h][k,query>e[-1] if len(e) else np.ones(len(query),bool)]=np.nan
            if s=='BTCUSDT':btc[h]=mats[h][k].copy()
        if (k+1)%50==0:print(f'C1 EVOLUTION {k+1}/{len(universe)}',flush=True)
    out={}
    for h in HORIZONS:
        br,med,n,cov=cross_section(mats[h],min_coverage)
        for j,lag in enumerate(LAGS):
            ix=inv[:,j]
            for name,a in [('btc_return',btc[h]),('breadth',br),('median_return',med)]:
                out[f'evo_{name}_{h}m_lag{lag}m']=a[ix]
                if lag:out[f'evo_{name}_change_{h}m_lag{lag}m']=a[inv[:,0]]-a[ix]
            out[f'evo_coverage_{h}m_lag{lag}m']=cov[ix]
    return pd.DataFrame(out,index=events.index)


def tables(symbol,bars):
    f,e,x,_=lifecycle.scan_symbol(symbol,bars,CFG,'UQ_C1_RECONSTRUCTED_30M')
    f=pd.DataFrame(f,columns=lifecycle.FORMATION_COLS);e=pd.DataFrame(e,columns=lifecycle.EVENT_COLS);x=pd.DataFrame(x,columns=lifecycle.END_COLS)
    # Native link computation is prefix stable; only links with linked_at<=cutoff consumed.
    links=zones.pair_links(f,e)
    return f,e,x,links


def snapshot(bars,tables_,cutoff):
    f,e,x,links=tables_
    b=bars.loc[bars.timestamp+TF<=cutoff]
    f=f.loc[f.formation_closed_ts.astype('int64')<=cutoff]; e=e.loc[e.observed_closed_ts.astype('int64')<=cutoff]
    # Future end states and their counters are not exposed to native score.
    x=x.loc[(x.end_closed_ts.astype('int64')<cutoff) & x.level_id.isin(f.level_id)].copy()
    links=links.loc[links.linked_at.astype('int64')<=cutoff]
    scores=hierarchy.score_asof(f,e,x,b,cutoff)
    z,_=zones.snapshot_zones(f,e,x,b,links,cutoff)
    active=z.loc[z.lifecycle.eq('ACTIVE_TTL')].copy() if len(z) else z
    # All fully active native zones, including unmerged singleton zones. Partial expired bands excluded.
    ep,_,summ=behavior.reconstruct_episode_tables(active,e,cutoff) if len(active) else (pd.DataFrame(columns=behavior.EP_COLS),None,pd.DataFrame(columns=behavior.SUMMARY_COLS))
    atr=lifecycle._atr(b,len(b)-1,14)
    return active,scores,ep,summ,atr


def structural_features(snap,price,side):
    z,scores,ep,summ,atr=snap
    row={'hllx_active_levels':int(scores.state_at_cutoff.eq('ACTIVE').sum()),'hllx_active_zones':len(z),'hllx_inside_zones':0}
    if z.empty:return row
    inside=z.loc[z.low.le(price)&z.high.ge(price)]; up=z.loc[z.low.gt(price)].sort_values(['low','zone_id']); down=z.loc[z.high.lt(price)].sort_values(['high','zone_id'],ascending=[False,True]);row['hllx_inside_zones']=len(inside)
    u=float(up.iloc[0].low-price) if len(up) else np.nan; d=float(price-down.iloc[0].high) if len(down) else np.nan
    fav,adv=(u,d) if side=='LONG' else (d,u)
    for name,v in [('fav',fav),('adv',adv)]:
        row[f'hllx_room_{name}_pct']=100*v/price;row[f'hllx_room_{name}_atr']=v/atr if atr and atr>0 else np.nan
    gap=np.maximum(np.maximum(z.low-price,price-z.high),0)
    near=z.assign(gap=gap).sort_values(['gap','importance_score','zone_id'],ascending=[True,False,True]).iloc[0]
    row.update(hllx_near_zone_id=near.zone_id,hllx_near_distance_pct=100*near.gap/price,hllx_near_score=near.importance_score,hllx_near_members=near.members,hllx_near_age_days=near.age_days,hllx_near_created_ms=near.created_at,hllx_near_last_response=near.last_response)
    s=summ.loc[summ.zone_id.eq(near.zone_id)].iloc[0]; p=ep.loc[ep.zone_id.eq(near.zone_id)]
    for dest,src in [('defended','defended_only'),('lost','lost_only'),('pending','pending'),('mixed','mixed'),('episodes','episodes'),('tests_unique','tests_unique')]:row['hllx_near_'+dest]=s[src]
    for direction in ('ABOVE','BELOW'):row['hllx_near_defended_'+direction.lower()]=int((p.side.eq(direction)&p.state.eq('DEFENDED')).sum())
    return row


def structure(events,origin,load):
    rows={}
    for k,(symbol,g) in enumerate(events.groupby('symbol',sort=False)):
        grid=load(symbol); a,e=aggregate(grid,origin,30); good=valid_ohlcv(a)
        # Require hierarchy's original 260-bar contiguous history; gaps reset all zone evidence.
        segment=np.cumsum(~good); cache={}; snaps={}
        for ix,r in g.iterrows():
            t=int(r.close_ms);j=int(np.searchsorted(e,t,side='right')-1); i=(t-origin)//STEP-1
            row={'hllx_asof_ms':t,'hllx_status':'INSUFFICIENT_HISTORY'}
            if t%STEP or j<0 or not good[j] or not 0<=i<len(grid) or not valid_ohlcv(grid[i:i+1])[0]:rows[ix]=row;continue
            seg=int(segment[j]); mask=good&(segment==seg); n=int((mask & (e<=e[j])).sum())
            row['hllx_history_bars']=n
            if n<260:rows[ix]=row;continue
            # Clip computation at last queried closed candle in the segment; no later history needed.
            if seg not in cache:
                maximum=(int(g.close_ms.max())//TF)*TF; use=mask&(e<=maximum)
                b=pd.DataFrame(a[use,:6],columns=['open','high','low','close','volume','quoteVolume']);b['timestamp']=e[use]-TF
                cache[seg]=(b,tables(symbol,b))
            cutoff=int(e[j]);key=(seg,cutoff)
            if key not in snaps:snaps[key]=snapshot(*cache[seg],cutoff)
            row.update(hllx_status='OK',hllx_boundary_ms=cutoff);row.update(structural_features(snaps[key],grid[i,3],r.direction));rows[ix]=row
        if (k+1)%25==0:print(f'C1 HLL {k+1}/{events.symbol.nunique()}',flush=True)
    out=pd.DataFrame.from_dict(rows,orient='index').reindex(events.index)
    for c in FEATURES:
        if c.startswith('hllx_') and c not in out:out[c]=np.nan
    return out


def read_c(root):
    m=json.loads((root/'summary.json').read_text());
    if m['version']!='UQ_CONTEXT_STRUCTURE_V168_C' or m['phase']!='COMPLETE' or (root/'RUNNING').exists():raise ValueError('Incomplete C')
    for name,h in m['file_hashes'].items():
        if Path(name).name!=name or sha(root/name)!=h:raise ValueError('C hash mismatch: '+name)
    f=pd.read_csv(root/'signals_context.csv.gz',dtype={'pair_id':str})
    if len(f)!=m['signals'] or f[ID].isna().any().any() or f.duplicated(ID).any():raise ValueError('C identity')
    return m,f


def pre_rules():
    # Fixed research grid; designed after looking at prior November, not independent validation.
    yield 'base',[]
    for room in (.5,1.,2.):
        yield f'native_room_ge_{room}',[('hllx_room_fav_pct','>=',room)]
        yield f'contrary_native_room_ge_{room}',[('market_alignment_15m','==','HEADWIND'),('hllx_room_fav_pct','>=',room)]
    for atr in (1.,2.,3.):yield f'native_room_atr_ge_{atr}',[('hllx_room_fav_atr','>=',atr)]
    yield 'near_defended',[('hllx_near_defended','>=',1)]
    yield 'near_defended_support',[('hllx_near_defended_above','>=',1),('hllx_near_distance_pct','<',.5)]
    yield 'near_merged',[('hllx_near_members','>=',2)]
    yield 'near_tier_B',[('hllx_near_score','>=',55)]
    for lag in (5,15,30):
        for h in (5,15,30):
            for op,label in [('>=','recover'),('<','deteriorate')]:
                yield f'breadth_{h}m_{label}_{lag}m',[(f'evo_breadth_change_{h}m_lag{lag}m',op,0)]
                yield f'btc_{h}m_{label}_{lag}m',[(f'evo_btc_return_change_{h}m_lag{lag}m',op,0)]
    yield 'pressure_then_breadth_recovery',[('evo_breadth_15m_lag15m','<',30),('evo_breadth_change_15m_lag15m','>=',10)]
    yield 'pressure_recovery_room',[('evo_breadth_15m_lag15m','<',30),('evo_breadth_change_15m_lag15m','>=',10),('hllx_room_fav_pct','>=',1)]
    yield 'btc_negative_deceleration_room',[('evo_btc_return_15m_lag0m','<',0),('evo_btc_return_change_15m_lag15m','>=',0),('hllx_room_fav_pct','>=',1)]


def select(f,rule):
    selected=pd.Series(True,index=f.index);known=selected.copy()
    for col,op,v in rule:
        if col not in FEATURES and col!='market_alignment_15m':raise ValueError('Not PRE: '+col)
        x=f[col] if col=='market_alignment_15m' else pd.to_numeric(f[col],errors='coerce').replace([np.inf,-np.inf],np.nan)
        k=x.notna(); k=k&~x.isin(['UNKNOWN','UNAVAILABLE','MISSING']) if col=='market_alignment_15m' else k
        known &= k; selected &= (x.ge(v) if op=='>=' else x.lt(v) if op=='<' else x.eq(v)).fillna(False)
    return selected&known,known


def executed_days(g,slots):
    if g.empty:return 0
    g=g.reset_index(drop=True); order=entry_orders(g,[ORDERS[2]])[ORDERS[2]]
    _,ledger=Executions(g).account(order,slots,True,detail=True)
    ix=ledger.index[ledger.decision.eq('Ejecutada')]
    return pd.to_datetime(g.loc[ix,'entry_ms'],unit='ms',utc=True).dt.floor('D').nunique()


def research(f,slots,min_group,min_days,top):
    # All cohorts descriptive; candidate selection only DEV, never CHECK.
    populations={'all':pd.Series(True,index=f.index),'exhaustion':pd.to_numeric(f.p_exhaustion_24,errors='coerce').eq(1),'original':list(ablation_masks(f))[-1][1]}
    devrows=[]; frozen=[]; rules=dict(pre_rules()); refs=[]; daily=[]
    for pop,mask in populations.items():
        g=f.loc[mask & f.periodo.eq('dev')]; base=metrics(g,slots)
        for name,rule in rules.items():
            m,k=select(g,rule); h=g.loc[m]; comp=g.loc[k&~m]; stats=metrics(h,slots); known_base=base if k.all() else metrics(g.loc[k],slots); days_exec=executed_days(h,slots)
            eligible=bool(name!='base' and len(g)>0 and k.mean()>=.8 and len(comp)>=min_group and len(h)>=min_group and stats['operaciones']>=min_group and days_exec>=min_days)
            devrows.append(dict(population=pop,rule=name,known=int(k.sum()),unknown=int((~k).sum()),complement=len(comp),eligible=eligible,executed_days=days_exec,lift_signal=stats['mean_signal_net']-comp.neto_pct.mean(),delta_account=stats['retorno_cuenta_pct']-base['retorno_cuenta_pct'],delta_known_account=stats['retorno_cuenta_pct']-known_base['retorno_cuenta_pct'],**stats))
    d=pd.DataFrame(devrows)
    for pop in populations:
        rank=d.loc[d.population.eq(pop)&d.eligible&d.lift_signal.gt(0)&d.delta_account.gt(0)&d.delta_known_account.gt(0)&d.retorno_cuenta_pct.gt(0)].sort_values(['delta_account','rule'],ascending=[False,True]).head(top)
        frozen.extend((pop,r) for r in rank.rule)
    # Predeclared reference families, plus frozen DEV winners. Do not export a CHECK-sorted leaderboard.
    names=['base','native_room_ge_1.0','contrary_native_room_ge_1.0','near_defended_support','pressure_then_breadth_recovery','pressure_recovery_room','btc_negative_deceleration_room']
    for pop,mask in populations.items():
        for name in dict.fromkeys(names+[r for p,r in frozen if p==pop]):
            for period in ('dev','check'):
                g=f.loc[mask & f.periodo.eq(period)];m,k=select(g,rules[name]);h=g.loc[m]; stats=metrics(h,slots); _,pnl=account(h,slots)
                refs.append(dict(population=pop,rule=name,periodo=period,dev_selected=(pop,name) in frozen,known=int(k.sum()),unknown=int((~k).sum()),executed_days=executed_days(h,slots),**stats))
                for day,v in pnl.items():daily.append(dict(population=pop,rule=name,periodo=period,day=str(day.date()),pnl_contribution=v))
    return d,pd.DataFrame(refs),pd.DataFrame(daily),[dict(population=p,name=n,conditions=rules[n]) for p,n in frozen]


def run(args):
    root=Path(args.c_run).resolve();out=Path(args.out).resolve();ch=sha(root/'summary.json');c,f=read_c(root)
    ar=Path(c['source']);a,af=load_a(ar,c['config']['horizon']);
    if sha(ar/'summary.json')!=c['source_sha256']:raise ValueError('A changed')
    cols=ID+['neto_pct','capital_libre_ms','resultado','tf'];pd.testing.assert_frame_equal(f[cols].reset_index(drop=True),af[cols].reset_index(drop=True),check_dtype=False,check_exact=False,rtol=1e-12,atol=1e-12)
    pr=Path(a['parent']);src=Path(a['source']);ds=Path(c['dataset']);p=json.loads((pr/'summary.json').read_text());plan=json.loads((ds/'plan.json').read_text());hashes=p['source_hashes']
    if sha(pr/'summary.json')!=a['parent_sha256'] or sha(src/'summary.json')!=a['source_sha256']:raise ValueError('Parent changed')
    if hashlib.sha256(json.dumps([plan,hashes],sort_keys=True).encode()).hexdigest()!=c['dataset_sha256'] or p['dataset_sha256']!=c['dataset_sha256']:raise ValueError('Dataset changed')
    universe=c['universe'];
    if len(set(universe))!=len(universe) or set(universe)!=set(hashes) or 'BTCUSDT' not in universe:raise ValueError('Universe mismatch')
    for path in (root,ar,pr,src,ds):
        path=path.resolve()
        if out==path or path in out.parents or out in path.parents:raise ValueError('Output overlaps source')
    def load(s):
        g,m=load_symbol(ds,plan,s)
        if m['sha256']!=hashes[s]:raise ValueError('Changed dataset symbol '+s)
        return g
    out.mkdir(parents=True,exist_ok=False);(out/'RUNNING').touch(); print(f'UQ168C1 signals={len(f)} universe={len(universe)}',flush=True)
    ev=evolution(f[ID],universe,plan['origin_ms'],load,args.min_coverage); st=structure(f[ID],plan['origin_ms'],load)
    if not ev.index.equals(f.index) or not st.index.equals(f.index) or not st.hllx_asof_ms.eq(f.close_ms).all():raise ValueError('Snapshot identity mismatch')
    if 'hllx_boundary_ms' in st and st.hllx_boundary_ms.gt(f.close_ms).any():raise ValueError('Future boundary')
    enriched=pd.concat([f,ev,st],axis=1)
    if enriched.columns.duplicated().any():raise ValueError('Duplicate features')
    enriched.to_csv(out/'signals_c1.csv.gz',index=False,compression='gzip')
    pd.DataFrame([dict(feature=k,**v) for k,v in FEATURES.items()]).to_csv(out/'dictionary_c1.csv',index=False)
    pd.DataFrame([dict(periodo=period,feature=col,known=int(g[col].notna().sum()),total=len(g),coverage_pct=100*g[col].notna().mean()) for period,g in enriched.groupby('periodo') for col in FEATURES]).to_csv(out/'coverage_c1.csv',index=False)
    enriched.groupby(['periodo','hllx_status']).size().rename('signals').reset_index().to_csv(out/'hll_status.csv',index=False)
    d,res,daily,frozen=research(enriched,args.slots,args.min_group,args.min_days,args.top);d.to_csv(out/'research_dev.csv',index=False);res.to_csv(out/'reference_comparison.csv',index=False);daily.to_csv(out/'daily_contributions.csv',index=False)
    (out/'frozen_rules.json').write_text(json.dumps(frozen,indent=2,ensure_ascii=False)); (out/'rule_catalog.json').write_text(json.dumps(dict(pre_rules()),indent=2))
    if sha(root/'summary.json')!=ch or sha(ar/'summary.json')!=c['source_sha256'] or sha(pr/'summary.json')!=a['parent_sha256'] or sha(src/'summary.json')!=a['source_sha256']:raise ValueError('Parent manifest changed during run')
    import engine.live.data.quant_features_context_v168c as c_module
    import engine.live.data.quant_features_research_v168b as b_module
    import engine.live.data.quant_features_execution_v164 as exec_module
    import engine.live.data.quant_context_history_v1 as context_module
    import engine.live.data.rsi_pump_divergence_v2 as rsi_module
    import engine.live.data.rsi_market_history_v351 as history_module
    mods=[lifecycle,hierarchy,zones,behavior,c_module,b_module,exec_module,context_module,rsi_module,history_module]; code={Path(x.__file__).name:sha(x.__file__) for x in mods};code[Path(__file__).name]=sha(__file__)
    report=dict(version=VERSION,phase='COMPLETE',mode='OFFLINE_REUSED_NOVEMBER_EXPLORATORY',source=str(root),source_sha256=ch,dataset_sha256=c['dataset_sha256'],signals=len(f),new_features=len(FEATURES),rules_tested=len(d),frozen=len(frozen),config=vars(args),code_hashes=code,notes=['Native hierarchy 30m Config max_age_bars=2880, minimum contiguous 260 bars; original C columns unchanged','Only fully active native zones for room; no obstacle is unknown; nearest is geometric, not validated support','Breadth uses exact rolling returns and fixed symbol universe; distinct from C calendar breadth','Rules selected on DEV only, references predeclared after prior November results; no independent validation','No new exit matrix, no multiple-testing inference; daily contributions descriptive','No native Multi-Swing/Reaction replay or dashboard changes'],file_hashes={x.name:sha(x) for x in out.iterdir() if x.is_file() and x.name!='RUNNING'})
    (out/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False));(out/'RUNNING').unlink();print('UQ168C1_COMPLETE',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--c-run',required=True);p.add_argument('--out',required=True);p.add_argument('--slots',type=int,default=1);p.add_argument('--min-coverage',type=float,default=.8);p.add_argument('--min-group',type=int,default=20);p.add_argument('--min-days',type=int,default=5);p.add_argument('--top',type=int,default=3);a=p.parse_args()
    if not (1<=a.slots<=10 and 0<a.min_coverage<=1 and a.min_group>=5 and a.min_days>=2 and 0<=a.top<=10):p.error('Invalid parameters')
    run(a)
if __name__=='__main__':main()

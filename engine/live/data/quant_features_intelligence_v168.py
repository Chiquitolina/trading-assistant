"""UQ V1.6.8-A: offline PRE diagnostics using frozen V1.6 cases and native replays."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

VERSION = 'UQ_FEATURE_INTELLIGENCE_V168_A'
ID = ['symbol','pair_id','periodo','direction','close_ms','entry_ms']
ANCHOR = ['symbol','pair_id','direction','tf','close_ms','entry_ms']
SCALES = (24,48,96,120)
# Explicit PRE allowlist: never select columns by a generic numeric dtype or by absence of POST prefix.
FAMILIES = {
    'RSI': 'rsi_h1 rsi_h2 delta_rsi rsi_dip rsi_extreme'.split(),
    'geometry': 'move_pct impulse_atr impulse_percentile impulse_robust_z impulse_rv extension_pct height_atr first_impulse_atr second_impulse_atr pullback_ratio speed1_atr_bar speed2_atr_bar speed_ratio acceleration_atr_bar gap_bars duration_bars pullback_impulse_pct pullback_price_pct pullback_atr'.split(),
    'volume': 'volume_rel20 volume_slot_rel volume_baseline_quote h1_volume_rel valley_volume_rel h2_volume_rel impulse1_volume_mean_rel pullback_volume_mean_rel pullback_volume_peak_rel impulse2_volume_mean_rel pullback_vs_impulse1_volume impulse2_vs_impulse1_volume h2_vs_h1_volume pullback_efficiency volume_concentration pullback_volume_concentration impulse1_volume_concentration impulse2_volume_concentration pullback_top3_share impulse1_bars pullback_bars impulse2_bars pullback_volume_sum_rel'.split(),
    'delta': [f'{leg}_{x}' for leg in ('base','h1','valley','h2') for x in ('delta_pct','upper_delta_pct','lower_delta_pct')] + [f'{leg}_{x}' for leg in ('i1','pb','i2') for x in ('buy_quote','sell_quote','delta_quote','delta_pct','agg_records','aligned_delta_pct')] + 'h2_vs_h1_aligned_delta_change i2_vs_i1_aligned_delta_change i2_vs_i1_quote_mean'.split() + [f'aligned_delta_pct_{n}' for n in SCALES],
    'footprint': [f'{leg}_{x}' for leg in ('base','h1','valley','h2') for x in ('poc_rel','buy_imbalance_bins','sell_imbalance_bins','buy_stack','sell_stack')],
    'cvd': ['cvd_h2_minus_h1'] + [f'{x}_{n}' for n in SCALES for x in ('cvd_prior_pivots','cvd_level_contacts','cvd_active_levels','cvd_progress_pct')],
    'efficiency': [f'{leg}_price_efficiency' for leg in ('i1','pb','i2')] + [f'efficiency_{n}' for n in SCALES],
}
NUMERIC = {col: fam for fam, cols in FAMILIES.items() for col in cols}
BASE_PATTERNS = 'cvd_div delta_div volume_div weak_i2_volume counter_valley poc_shift footprint_edge_div footprint_stack_div exhaustion capitulation_proxy absorption_proxy triple_anchor triple_extreme90 cvd_and_footprint cvd_and_volume cvd_and_delta'.split()
SCALE_PATTERNS = 'price_cvd_div triple triple_extreme exhaustion absorption_proxy cvd_level_break cvd_trend_break'.split()
PATTERNS = ['p_'+k for k in BASE_PATTERNS] + [f'p_{k}_{n}' for n in SCALES for k in SCALE_PATTERNS]
BINARY = PATTERNS + 'cvd_extreme_confirm mechanism_exhaustion mechanism_capitulation mechanism_pressure mechanism_absorption_proxy'.split()
COHORTS = ['ALL','M1>=5','M1>=10','M2>=99','M0>=10']


def sha(path):
    h = hashlib.sha256()
    with open(path,'rb') as stream:
        for b in iter(lambda:stream.read(1024*1024),b''): h.update(b)
    return h.hexdigest()


def read_checked(path, digest):
    if sha(path) != digest: raise ValueError(f'Hash mismatch: {path}')
    return json.loads(path.read_text())


def number(s):
    return pd.to_numeric(s, errors='coerce').replace([np.inf,-np.inf],np.nan)


def restore_rsi(z, events):
    cols = ['rsi_h1','rsi_h2','delta_rsi']
    z = z.copy()
    for col in cols:
        if col not in z: z[col] = np.nan
    missing = z[cols].isna().any(axis=1)
    if missing.any():
        e = events.loc[events.stage.eq('FORMATION'),ANCHOR+cols]
        recovered = z.loc[missing,ANCHOR].merge(e,on=ANCHOR,how='left',validate='one_to_one')
        if recovered[cols].isna().any().any(): raise ValueError('RSI original incompleto')
        for col in cols:
            z.loc[missing,col] = z.loc[missing,col].fillna(pd.Series(recovered[col].to_numpy(),index=z.index[missing]))
    return z


def load_cases(root, m, parent, parent_root, args):
    parts = []
    cols = set(ANCHOR + ['stage','flow_status','volume_status','cohort_'+args.cohort] + list(NUMERIC) + BINARY)
    for symbol in args.symbols or m['symbols']:
        rel = f'cases/{parent_root.name}/{symbol}.csv.gz'
        path = root/rel
        if sha(path) != m['file_hashes'][rel]: raise ValueError(f'Hash mismatch: {rel}')
        z = pd.read_csv(path,usecols=lambda k:k in cols,dtype={'pair_id':str})
        if z.empty: continue
        required = set(ANCHOR + ['stage','flow_status','cohort_'+args.cohort])
        if args.pattern != 'ALL': required.add(args.pattern)
        if not required <= set(z): raise ValueError(f'{rel}: missing {required-set(z)}')
        if not z.symbol.eq(symbol).all() or not z.stage.eq('FORMATION').all(): raise ValueError(f'Identity: {rel}')
        z = z[z.tf.eq(args.tf)&z.direction.isin(['LONG','SHORT'] if args.side=='BOTH' else [args.side])&z['cohort_'+args.cohort].eq(True)].copy()
        if args.pattern != 'ALL': z = z[z[args.pattern].eq(1)].copy()
        if args.flow_ok: z = z[z.flow_status.eq('OK')].copy()
        if z.empty: continue
        if args.candidate:
            rsi = ['rsi_h1','rsi_h2','delta_rsi']
            if any(c not in z for c in rsi) or z.reindex(columns=rsi).isna().any().any():
                erel = f'events/{symbol}.csv.gz'; ep = parent_root/erel
                if sha(ep)!=parent['file_hashes'][erel]: raise ValueError(f'Hash mismatch: {erel}')
                z = restore_rsi(z,pd.read_csv(ep,dtype={'pair_id':str}))
            z = z[z.rsi_h1.gt(10)&z.rsi_h1.le(15)&z.delta_rsi.between(3,10)]
        parts.append(z)
    if not parts: return pd.DataFrame(columns=ANCHOR+['flow_status','periodo'])
    z = pd.concat(parts,ignore_index=True)
    if z[ANCHOR].isna().any().any() or z.duplicated(['symbol','pair_id','close_ms']).any(): raise ValueError('Incomplete or duplicate signal identity')
    bounds = {'dev':(max(m['start_ms'],parent['calibration_end_ms']),min(m['end_ms'],parent['development_end_ms'])),
              'check':(max(m['start_ms'],parent['development_end_ms']),min(m['end_ms'],parent['end_ms']))}
    return pd.concat([z[z.close_ms.gt(lo)&z.close_ms.le(hi)].assign(periodo=k) for k,(lo,hi) in bounds.items()],ignore_index=True)


def measure(frame, min_group=20):
    """Descriptive only. Unknown, neutral and small samples are not hidden."""
    rows=[]
    for period, base in frame.groupby('periodo',sort=False):
        for population, f in [('all',base),('executed',base[base.decision.eq('Ejecutada')]),('omitted',base[~base.decision.eq('Ejecutada')])]:
            y=number(f.neto_pct)
            for feature in [*NUMERIC,*BINARY]:
                x=number(f[feature]) if feature in f else pd.Series(np.nan,index=f.index,dtype=float)
                binary=feature in BINARY
                if binary: x=x.where(x.isin([0,1]))
                w,l=x[y.gt(0)].dropna(),x[y.lt(0)].dropna()
                n,k=len(w),len(l); vals=pd.concat([w,l],ignore_index=True)
                auc=(vals.rank().iloc[:n].sum()-n*(n+1)/2)/(n*k) if n and k else np.nan
                a,b=y[x.eq(1)],y[x.eq(0)]
                rows.append(dict(periodo=period,population=population,feature=feature,family=NUMERIC.get(feature,'pattern'),kind='binary' if binary else 'numeric',total=len(f),known=int(x.notna().sum()),unknown=int(x.isna().sum()),neutral_known=int((y.eq(0)&x.notna()).sum()),wins_known=n,losses_known=k,median_win=w.median(),median_loss=l.median(),auc_win_higher=auc,yes_n=len(a) if binary else np.nan,no_n=len(b) if binary else np.nan,yes_mean_net=a.mean() if binary else np.nan,no_mean_net=b.mean() if binary else np.nan,yes_win_pct=100*a.gt(0).mean() if binary else np.nan,no_win_pct=100*b.gt(0).mean() if binary else np.nan,sample_ok=(min(len(a),len(b))>=min_group if binary else min(n,k)>=min_group)))
    return pd.DataFrame(rows)


def run(args):
    from engine.live.data.quant_features_tp_sl_v163 import prepare, execute
    from engine.live.data.quant_features_execution_v164 import Executions, entry_orders, ORDERS, at_horizon
    from engine.live.data.rsi_market_history_v351 import load_symbol
    from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
    root=Path(args.run).resolve(); out=Path(args.out).resolve()
    m=json.loads((root/'summary.json').read_text()); mh=sha(root/'summary.json')
    if m['version']!='UQ_CONFLUENCE_V16' or m['phase']!='COMPLETE' or (root/'RUNNING').exists(): raise ValueError('V1.6 incomplete')
    read_checked(root/'plan.json',m['plan_sha256'])
    parents=[p for p in m['parents'] if args.parent is None or p['name']==args.parent]
    found=[]
    for p in parents:
        pr=Path(p['path']).resolve(); pm=read_checked(pr/'summary.json',p['summary_sha256'])
        if args.tf in pm['tfs']: found.append((pr,pm,p['summary_sha256']))
    if len(found)!=1: raise ValueError('Select exactly one parent with this TF')
    pr,parent,ph=found[0]; dataset=Path(parent['dataset']).resolve()
    for src in [root,pr,dataset]:
        if out==src or src in out.parents or out in src.parents: raise ValueError('Output overlaps source')
    if out.exists(): raise FileExistsError(out)
    if args.symbols and (len(set(args.symbols))!=len(args.symbols) or not set(args.symbols)<=set(m['symbols'])): raise ValueError('Unknown/duplicate symbols')
    ds=json.loads((dataset/'plan.json').read_text())
    if m['dataset_sha256']!=parent['dataset_sha256'] or hashlib.sha256(json.dumps([ds,parent['source_hashes']],sort_keys=True).encode()).hexdigest()!=parent['dataset_sha256']: raise ValueError('Dataset plan hash mismatch')
    cases=load_cases(root,m,parent,pr,args)
    print(f'UQ168 candidates={len(cases)}',flush=True)
    if cases.empty: raise ValueError('No candidate signals in selected periods')
    def load(symbol):
        grid,meta=load_symbol(dataset,ds,symbol)
        if meta['sha256']!=parent['source_hashes'][symbol]: raise ValueError(f'Source changed: {symbol}')
        return grid,ds['origin_ms'],valid_ohlcv(grid)
    ends=dict(dev=min(m['end_ms'],parent['development_end_ms']),check=min(m['end_ms'],parent['end_ms']))
    levels=np.unique([args.tp,args.sl]); h=max(args.horizons)
    # Common maximum complete window for fair time-exit comparison; exclusions are explicit.
    paths=prepare(cases[ID],h,levels,load,ends,tuple(args.horizons))
    if paths.cases.empty: raise ValueError('No complete replay windows')
    out.mkdir(parents=True,exist_ok=False); (out/'RUNNING').touch()
    paths.excluded.to_csv(out/'exclusions.csv',index=False)
    summaries=[]; diagnostics=[]
    for horizon in args.horizons:
        window=at_horizon(paths,horizon)
        trades=execute(window,levels.tolist().index(args.tp),levels.tolist().index(args.sl),args.fee,args.slip,detail=True)
        chunks=[]
        for period,g in trades.groupby('periodo',sort=False):
            g=g.reset_index(drop=True)
            order=entry_orders(g,[ORDERS[2]])[ORDERS[2]]
            metrics,ledger=Executions(g).account(order,args.slots,unique_symbol=True,detail=True)
            summaries.append(dict(exit_min=horizon,periodo=period,**metrics))
            chunks.append(g.join(ledger[['decision','cupo','capital_asignado','aporte_neto']]))
        joined=pd.concat(chunks,ignore_index=True).merge(cases[ID+[c for c in cases if c not in ID]],on=ID,how='left',validate='one_to_one',indicator=True)
        if not joined['_merge'].eq('both').all(): raise ValueError('Signal reconciliation failed')
        joined=joined.drop(columns='_merge')
        joined.to_csv(out/f'signals_{horizon}m.csv.gz',index=False,compression='gzip')
        diagnostics.append(measure(joined,args.min_group).assign(exit_min=horizon))
        print(f'UQ168 horizon={horizon} evaluated={len(joined)}',flush=True)
    pd.DataFrame(summaries).to_csv(out/'execution_summary.csv',index=False)
    pd.concat(diagnostics,ignore_index=True).to_csv(out/'feature_diagnostics.csv',index=False)
    if sha(root/'summary.json')!=mh or sha(pr/'summary.json')!=ph: raise ValueError('Source manifest changed')
    report=dict(version=VERSION,phase='COMPLETE',mode='OFFLINE_EXPLORATORY_REUSED_NOVEMBER',source=str(root),source_sha256=mh,parent=str(pr),parent_sha256=ph,config=vars(args),selected=len(cases),evaluated=len(paths.cases),excluded=len(paths.excluded),flow_status=cases.flow_status.fillna('UNKNOWN').astype(str).value_counts().to_dict(),notes=['PRE allowlist; outcomes only after replay','Independent accounts per existing split; not new OOS','Common max complete horizon; no funding; ambiguous OHLC handled by V163','No ranking rules or matrix optimization in stage A'],file_hashes={f.name:sha(f) for f in out.iterdir() if f.is_file() and f.name!='RUNNING'})
    (out/'summary.json').write_text(json.dumps(report,indent=2,default=str,allow_nan=False))
    (out/'RUNNING').unlink(); print('UQ168_COMPLETE',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--parent');p.add_argument('--symbols',nargs='+')
    p.add_argument('--tf',type=int,choices=[1,3,5,15,60],default=3);p.add_argument('--side',choices=['LONG','SHORT','BOTH'],default='LONG');p.add_argument('--cohort',choices=COHORTS,default='M1>=10');p.add_argument('--pattern',choices=['ALL',*PATTERNS],default='p_exhaustion_24');p.add_argument('--candidate',action='store_true');p.add_argument('--flow-ok',action='store_true')
    p.add_argument('--tp',type=float,default=4);p.add_argument('--sl',type=float,default=2);p.add_argument('--horizons',nargs='+',type=int,default=[30]);p.add_argument('--fee',type=float,default=4);p.add_argument('--slip',type=float,default=1);p.add_argument('--slots',type=int,default=1);p.add_argument('--min-group',type=int,default=20)
    a=p.parse_args()
    if a.candidate and (a.tf,a.side,a.cohort,a.pattern)!=(3,'LONG','M1>=10','p_exhaustion_24'): p.error('--candidate requires original 3m LONG configuration')
    if not all(np.isfinite(x) for x in (a.tp,a.sl,a.fee,a.slip)) or not (0<a.tp<=5 and 0<a.sl<=5 and a.fee>=0 and a.slip>=0 and 1<=a.slots<=10 and a.min_group>=1 and all(1<=h<=120 for h in a.horizons)): p.error('Invalid parameters')
    a.horizons=sorted(set(a.horizons));run(a)

if __name__=='__main__': main()

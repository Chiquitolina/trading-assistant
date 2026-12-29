"""Descriptive aggregates with the original eligible-reference weighting."""
import pandas as pd
import numpy as np

METRICS={'mean_range':'Rango medio (%)','mean_eff':'Eficiencia (0–1)','mean_ret':'Retorno medio (%)','p_range_gt_0.16':'Excursión ≥ 0,16% (proporción)','mean_vol':'Volatilidad realizada (%)','p_up':'Retorno positivo (proporción)'}
BARRIERS=['up_first','down_first','ambiguous','neither','upper_hit','lower_hit']
HORIZONS=[1,3,5,10,15,30,60,120,240]

def weighted(d,keys):
    cols=[c for c in d if c not in list(keys)+['symbol','day','horizon','cohort','n','median_range'] and pd.api.types.is_numeric_dtype(d[c])]
    a=d[list(keys)+['n']].copy()
    for c in cols:a[c]=d[c]*d.n
    g=a.groupby(list(keys),as_index=False).sum()
    for c in cols:g[c]=g[c]/g.n.replace(0,np.nan)
    return g

def barriers(d):
    keys=['horizon','barrier_pct']
    b=d.groupby(keys,as_index=False)[['n',*BARRIERS,'sum_first_min']].sum()
    for k in BARRIERS:b[k+'_rate']=b[k]/b.n.replace(0,np.nan)
    b['mean_first_min']=b.sum_first_min/(b.up_first+b.down_first).replace(0,np.nan)
    return b

def replay_state(store,symbol,day,step):
    start=int(pd.Timestamp(day,tz='UTC').timestamp()*1000)
    if not 0<=step<=96:raise ValueError('Paso fuera del día UTC')
    cutoff=start+int(step)*900000
    candles=store.candles(symbol,day,cutoff)
    flow=store.flow(day,cutoff)
    current=flow[flow.time==cutoff].sort_values('quote60',ascending=False)
    return cutoff,candles,current

def flow_panel(d, symbols=None):
    """Recomputed within selected universe. Source rows are eligible at close."""
    if symbols is not None:d=d[d.symbol.isin(symbols)].copy()
    if d.empty:return d
    g=d.groupby('time')
    d=d.copy()
    d['rank_quote_pct']=g.quote60.rank(pct=True)
    d['breadth']=d.ret60.gt(0).groupby(d.time).transform('mean')
    d['dispersion']=g.ret60.transform('std')
    d['panel_n']=g.symbol.transform('size')
    return d

def sampled_paths(d):
    return d.groupby(['horizon','barrier_type','order'],as_index=False).agg(n=('order','size'),mean_prior_adverse=('prior_adverse_pct','mean'),mean_barrier=('barrier_pct','mean')).assign(rate=lambda x:x.n/x.groupby(['horizon','barrier_type']).n.transform('sum'))

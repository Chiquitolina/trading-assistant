"""UQ V1.2: derived PRE geometry and fixed-cohort descriptive statistics.
No detector changes, no fills, no network, no future-based selection.
"""
import numpy as np
import pandas as pd

VERSION = 'UQ_GEOMETRY_V12'
PROFILES = {'M1>=5': ('impulse_atr', 5.), 'M1>=10': ('impulse_atr', 10.),
            'M2>=99': ('impulse_percentile', 99.), 'M0>=10': ('move_pct', 10.)}
STAGES = ('FORMATION', 'CONFIRM_1', 'CONFIRM_2', 'REJECTION')
BINS = {
    'pullback_impulse_pct': ([0,10,20,30,50,70,100,np.inf], ['0-10','10-20','20-30','30-50','50-70','70-100','100+']),
    'pullback_price_pct': ([0,.25,.5,1,2,5,10,np.inf], ['0-.25','.25-.5','.5-1','1-2','2-5','5-10','10+']),
    'pullback_atr': ([0,.5,1,2,3,5,10,np.inf], ['0-.5','.5-1','1-2','2-3','3-5','5-10','10+']),
    'speed_ratio': ([0,.5,.8,1,1.5,2,np.inf], ['0-.5','.5-.8','.8-1','1-1.5','1.5-2','2+']),
}
GEOMETRY_FIELDS = ('pullback_impulse_pct','pullback_price_pct','pullback_atr','height_atr','extension_pct','speed_ratio','first_impulse_atr','second_impulse_atr','gap_bars','delta_rsi','volume_slot_rel')
REQUIRED = ('direction','base_price','h1_price','h2_price','base_atr','pullback_ratio','first_impulse_atr','second_impulse_atr','height_atr')


def enrich(e):
    """Derive valley from original ratio and first impulse in price units.
    Independent of ATR when ATR is unavailable. Invalid geometry is NA, not 0.
    Keep original columns and do not clip ratios above 100%.
    """
    f=e.copy()
    if f.empty:
        for k in ('pullback_impulse_pct','pullback_price_pct','pullback_atr','valley_price','geometry_valid','geometry_atr_consistent'):
            f[k]=pd.Series(dtype=bool if k.startswith('geometry_') else float)
        return f
    missing=set(REQUIRED)-set(f)
    if missing:raise ValueError('Missing geometry fields: '+str(sorted(missing)))
    base,h1,h2,atr,ratio,first_atr,second_atr,height=(pd.to_numeric(f[k],errors='coerce').to_numpy(float) for k in REQUIRED[1:])
    sign=np.where(f.direction.eq('SHORT'),1.,np.where(f.direction.eq('LONG'),-1.,np.nan))
    first=sign*(h1-base); height_price=sign*(h2-h1); retro=ratio*first; valley=h1-sign*retro
    valid=(np.isfinite(sign)&np.isfinite(first)&np.isfinite(ratio)&np.isfinite(valley)&np.isfinite(height_price)&(base>0)&(h1>0)&(h2>0)&(first>0)&(ratio>=0)&(valley>0)&(height_price>0))
    f['geometry_valid']=valid
    f['pullback_impulse_pct']=np.where(valid,100*ratio,np.nan)
    f['pullback_price_pct']=np.where(valid,100*retro/np.where(h1>0,h1,np.nan),np.nan)
    f['valley_price']=np.where(valid,valley,np.nan)
    pb=np.divide(retro,atr,out=np.full(len(f),np.nan),where=valid&np.isfinite(atr)&(atr>0))
    f['pullback_atr']=pb
    f['geometry_atr_consistent']=valid&np.isfinite(pb)&np.isclose(pb,ratio*first_atr,rtol=1e-8,atol=1e-9)&np.isclose(second_atr,height+pb,rtol=1e-8,atol=1e-9)
    return f


def apply_ranges(e,ranges):
    """Inclusive bounds on already selected population; no alternate-H2 promotion."""
    mask=pd.Series(True,index=e.index)
    for key,(lo,hi) in ranges.items():
        if key not in GEOMETRY_FIELDS or key not in e or not np.isfinite([lo,hi]).all() or lo>hi:raise ValueError('Invalid filter '+key)
        mask &= pd.to_numeric(e[key],errors='coerce').between(lo,hi)
    return e.loc[mask].copy()


def visible_fields(e,show_post):
    return [c for c in e if show_post or not (c.startswith(('mfe_','mae_','return_')) or c=='entry_ms')]


def select_cohort(e,profile):
    """Freeze first qualifying FORMATION per H1 then first H1 per H2.
    Only then join stages. Geometry filters never reselect H2.
    """
    if e.empty:return e.copy()
    key,cut=PROFILES[profile];keys=['symbol','tf','direction'];ids=keys+['pair_id']
    f=e[e.stage.eq('FORMATION')&e[key].ge(cut)].sort_values(['h2_ms','anchor_ms','pair_id'])
    f=f.drop_duplicates(keys+['anchor_ms']).drop_duplicates(keys+['h2_ms'])
    return e[e.stage.isin(STAGES)].merge(f[ids],on=ids,how='inner',validate='many_to_one')


def evaluate(g,h,lo,hi):
    selected=g[g.close_ms.gt(lo)&g.close_ms.le(hi)]
    cols=[f'return_{h}',f'mfe_{h}',f'mae_{h}']
    valid=np.isfinite(selected[cols].to_numpy(float)).all(axis=1)&selected.entry_ms.ge(selected.close_ms)&(selected.entry_ms+h*60000<=hi)
    return selected,selected.loc[valid]


def stats(selected,evaluated,h):
    r=evaluated[f'return_{h}']; assets=evaluated.groupby('symbol')[f'return_{h}']; n=len(r)
    return dict(selected=len(selected),evaluable=n,censored=len(selected)-n,assets=evaluated.symbol.nunique(),days=int((evaluated.close_ms//86400000).nunique()),
                mean_pct=r.mean(),median_pct=r.median(),mfe_median_pct=evaluated[f'mfe_{h}'].median(),mae_median_pct=evaluated[f'mae_{h}'].median(),
                positive_pct=100*(r>0).mean() if n else np.nan,equal_asset_mean_pct=assets.mean().mean(),max_asset_share_pct=100*assets.size().max()/n if n else np.nan,
                sample_ok=bool(n>=50 and evaluated.symbol.nunique()>=10))


def groups(g):
    """Prespecified bins, including unknown geometry; overlapping FILTER rows not additive."""
    yield 'baseline','ALL',g
    for metric,(bounds,labels) in BINS.items():
        b=pd.cut(g[metric],bounds,labels=labels,right=False).astype(object).fillna('UNKNOWN')
        for label in [*labels,'UNKNOWN']:
            x=g[b.eq(label)]
            if len(x):yield metric,label,x
    pb=g.pullback_ratio.ge(.15);height=g.height_atr.ge(.5)
    valid=g.geometry_valid&np.isfinite(g.height_atr)
    for label,m in [('PB',pb),('HEIGHT',height),('BOTH',pb&height),('BOTH_SLOW',pb&height&g.speed_ratio.le(.8))]:
        yield 'filter',label,g[valid&m]
    for p in (False,True):
        for h in (False,True):yield 'factorial',f'PB{int(p)}_HEIGHT{int(h)}',g[valid&pb.eq(p)&height.eq(h)]
    if (~valid).any():yield 'factorial','UNKNOWN',g[~valid]


def matrix_for_cohort(e,summary,profile,run_id):
    rows=[]
    for (tf,side,stage),g in e.groupby(['tf','direction','stage'],sort=True):
        for dimension,bucket,x in groups(g):
            for h in summary['horizons']:
                row=dict(run=run_id,profile=profile,tf=int(tf),direction=side,stage=stage,dimension=dimension,bucket=bucket,horizon_min=int(h))
                for split,lo,hi in [('dev',summary['calibration_end_ms'],summary['development_end_ms']),('check',summary['development_end_ms'],summary['end_ms'])]:
                    a,b=evaluate(x,h,lo,hi);row.update({split+'_'+k:v for k,v in stats(a,b,h).items()})
                rows.append(row)
    return rows

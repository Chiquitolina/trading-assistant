"""Causal volume anatomy for existing UQ pairs, in quote currency. No new detection."""
import numpy as np
import pandas as pd
from engine.live.data.rsi_pump_divergence_v2 import valid_ohlcv
from engine.live.data.quant_features_geometry_v12 import enrich

VERSION='UQ_VOLUME_V13'
REF_BARS=20
FIELDS=('volume_baseline_quote','h1_volume_rel','valley_volume_rel','h2_volume_rel',
        'impulse1_volume_mean_rel','pullback_volume_mean_rel','pullback_volume_peak_rel',
        'impulse2_volume_mean_rel','pullback_vs_impulse1_volume','impulse2_vs_impulse1_volume',
        'h2_vs_h1_volume','pullback_efficiency','volume_concentration','pullback_volume_concentration',
        'impulse1_volume_concentration','impulse2_volume_concentration','pullback_top3_share',
        'impulse1_bars','pullback_bars','impulse2_bars','pullback_volume_sum_rel')
KEYS=['symbol','tf','direction','pair_id']
STATUS='volume_status'
FILTER_FIELDS=tuple(k for k in FIELDS if k!='volume_baseline_quote')
BINS={k: [0,.5,.75,1,1.5,2,3,5,np.inf] for k in ('valley_volume_rel','pullback_volume_mean_rel','pullback_volume_peak_rel','pullback_vs_impulse1_volume','impulse2_vs_impulse1_volume','h2_vs_h1_volume')}
BINS.update(pullback_efficiency=[0,.1,.25,.5,1,2,5,np.inf],volume_concentration=[0,.1,.25,.5,.75,1.0000000001],pullback_volume_concentration=[0,.25,.5,.75,1.0000000001])

def ratio(a,b):
    return float(a/b) if np.isfinite(a) and np.isfinite(b) and b>0 else np.nan

def pair_volume(b,t,row):
    """Exact stored anchor prices checked against source, disjoint regions.
    I1=[base,H1], PB=(H1,valley], I2=(valley,H2]. Reference is the
    preceding 20 complete candles BEFORE base, fixed for all regions.
    Volume at anchor candles includes the whole candle, not intrabar attribution.
    """
    result={k:np.nan for k in FIELDS}; result[STATUS]='INVALID_ANCHOR'
    try:
        ts=[int(row[k]) for k in ('base_ms','anchor_ms','valley_ms','h2_ms')]
        a,j,v,k=np.searchsorted(t,ts)
        if k>=len(t) or not np.array_equal(t[[a,j,v,k]],ts) or not a<j<v<k or ts[-1]>int(row['close_ms']):return result
        if row['direction'] not in ('LONG','SHORT'):return result
        side=1 if row['direction']=='SHORT' else -1
        ext,opp=(1,2) if side==1 else (2,1)
        actual=b[[a,j,v,k],[opp,ext,opp,ext]]
        expected=[row[x] for x in ('base_price','h1_price','valley_price','h2_price')]
        if not np.isfinite(actual).all() or not np.allclose(actual,expected,rtol=1e-8,atol=1e-12):return result
    except (ValueError,TypeError,IndexError,KeyError,OverflowError):return result
    result[STATUS]='GAP'
    if not valid_ohlcv(b[a:k+1]).all() or np.any(np.diff(t[a:k+1])!=int(row['tf'])*60000):return result
    q=b[:,5];i1=q[a:j+1];pb=q[j+1:v+1];i2=q[v+1:k+1];whole=q[a:k+1]
    result.update(impulse1_bars=len(i1),pullback_bars=len(pb),impulse2_bars=len(i2),
        pullback_vs_impulse1_volume=ratio(pb.mean(),i1.mean()),impulse2_vs_impulse1_volume=ratio(i2.mean(),i1.mean()),
        h2_vs_h1_volume=ratio(q[k],q[j]),volume_concentration=ratio(whole.max(),whole.sum()),
        pullback_volume_concentration=ratio(pb.max(),pb.sum()),impulse1_volume_concentration=ratio(i1.max(),i1.sum()),
        impulse2_volume_concentration=ratio(i2.max(),i2.sum()),pullback_top3_share=ratio(np.sort(pb)[-3:].sum(),pb.sum()))
    result[STATUS]='NO_BASELINE'
    if a<REF_BARS or not valid_ohlcv(b[a-REF_BARS:a]).all() or np.any(np.diff(t[a-REF_BARS:a+1])!=int(row['tf'])*60000):return result
    ref=q[a-REF_BARS:a].mean()
    if not np.isfinite(ref) or ref<=0:return result
    result.update(volume_baseline_quote=ref,h1_volume_rel=q[j]/ref,valley_volume_rel=q[v]/ref,h2_volume_rel=q[k]/ref,
        impulse1_volume_mean_rel=i1.mean()/ref,pullback_volume_mean_rel=pb.mean()/ref,pullback_volume_peak_rel=pb.max()/ref,
        impulse2_volume_mean_rel=i2.mean()/ref,pullback_volume_sum_rel=pb.sum()/ref,
        pullback_efficiency=ratio(float(row['pullback_atr']),pb.sum()/ref))
    result[STATUS]='OK' if all(np.isfinite(result[x]) for x in FIELDS) else 'PARTIAL_METRICS'
    return result

def build_features(e,grid,origin):
    from engine.live.data.rsi_pump_divergence_v2 import aggregate
    f=enrich(e[e.stage.eq('FORMATION')]); parts=[]
    if f.empty:return pd.DataFrame(columns=KEYS+[STATUS]+list(FIELDS))
    if f.duplicated(KEYS).any():raise ValueError('Duplicate formation')
    for tf,g in f.groupby('tf',sort=True):
        b,t=aggregate(grid,origin,int(tf));rows=[]
        for row in g.to_dict('records'):
            rows.append({**{x:row[x] for x in KEYS},**pair_volume(b,t,row)})
        parts.extend(rows)
    return pd.DataFrame(parts,columns=KEYS+[STATUS]+list(FIELDS))

def join_features(e,f):
    if f.duplicated(KEYS).any():raise ValueError('Duplicate volume identity')
    r=e.merge(f,on=KEYS,how='left',validate='many_to_one',indicator=True)
    if not r['_merge'].eq('both').all():raise ValueError('Missing formation metrics')
    return r.drop(columns='_merge')

def apply_volume_ranges(e,ranges):
    m=pd.Series(True,index=e.index)
    for key,(lo,hi) in ranges.items():
        if key not in FILTER_FIELDS or key not in e or not np.isfinite([lo,hi]).all() or lo>hi:raise ValueError('Invalid range '+key)
        m &= pd.to_numeric(e[key],errors='coerce').between(lo,hi)
    return e.loc[m].copy()

def volume_groups(g):
    yield 'baseline','ALL',g
    for metric,edges in BINS.items():
        labels=[f'{a:g}-{b:g}' for a,b in zip(edges,edges[1:])]
        # concentration last edge includes exactly 1
        if 'concentration' in metric:labels[-1]=labels[-1].split('-')[0]+'-1'
        b=pd.cut(g[metric],edges,labels=labels,right=False).astype(object).fillna('UNKNOWN')
        for name,x in g.groupby(b,sort=True):yield metric,name,x
    # Prespecified competitive hypotheses: relative volume low <0.75, high >=1.5;
    # PB shallow <20%, deep >=50%; middle retained, unknown never counted as low.
    for metric in ('valley_volume_rel','pullback_volume_mean_rel'):
        q=g[metric];p=g.pullback_impulse_pct
        vb=pd.Series(np.where(q<.75,'LOW',np.where(q>=1.5,'HIGH','MID')),index=g.index)
        pb=pd.Series(np.where(p<20,'SHALLOW',np.where(p>=50,'DEEP','MID')),index=g.index)
        lab=(vb+'_'+pb).where(np.isfinite(q)&np.isfinite(p),'UNKNOWN')
        for name,x in g.groupby(lab,sort=True):yield metric+'_x_depth',name,x
    q=g.pullback_volume_mean_rel;v=g.impulse2_vs_impulse1_volume
    lab=pd.Series(np.where(q>=1.5,'HIGH_PB','OTHER_PB'),index=g.index)
    lab=(lab+'_'+pd.Series(np.where(v<.8,'WEAK_I2','OTHER_I2'),index=g.index)).where(np.isfinite(q)&np.isfinite(v),'UNKNOWN')
    for name,x in g.groupby(lab,sort=True):yield 'pb_x_i2',name,x

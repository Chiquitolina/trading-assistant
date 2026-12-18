import pandas as pd
import numpy as np

WINDOWS=(1,3,5,10,15,30,60)

def pressure(d,t,n=20,res='1s',window=5):
    if d.empty:return d.copy()
    step=pd.Timedelta(res); out=[]
    for _,g in d.groupby('segment'):
        g=g.copy(); o=g[f'obi_{n}']; g['consensus']=np.sign(g[[f'obi_{k}' for k in (5,10,20,50)]]).mean(axis=1)
        for w in WINDOWS:
            r=o.rolling(f'{w}s',min_periods=max(2,int(np.ceil(w/step.total_seconds()*.7))))
            g[f'mean_{w}']=r.mean();g[f'ema_{w}']=o.ewm(halflife=pd.Timedelta(seconds=w),times=g.index).mean()
            g[f'positive_{w}']=(o>0).astype(float).rolling(f'{w}s',min_periods=2).mean()
        g['pressure']=g[f'mean_{window}'];g['move_bps']=g.mid.pct_change(periods=max(1,round(window/step.total_seconds())))*10000
        g['delta_window']=np.nan
        if not t.empty:
            for _,h in t.groupby('segment'):
                # Only inside observed trade coverage; missing bins inside a continuous segment are zero.
                idx=pd.date_range(h.index.min(),h.index.max(),freq=step)
                v=h.delta.reindex(idx,fill_value=0).rolling(f'{window}s',min_periods=max(1,int(np.ceil(window/step.total_seconds())))).sum()
                aligned=v.reindex(g.index);g['delta_window']=g.delta_window.combine_first(aligned)
        p=g.pressure; f=g[f'positive_{window}']; c=g.consensus; delta=g.delta_window; move=g.move_bps
        conditions={'pressure_long':(p>=.4)&(f>=.8)&(c>=.5),'pressure_short':(p<=-.4)&(f<=.2)&(c<=-.5),'divergence_long':(p>=.4)&(delta<0),'divergence_short':(p<=-.4)&(delta>0),'aggression_buy_flat':(delta>=2)&(move.abs()<=1),'aggression_sell_flat':(delta<=-2)&(move.abs()<=1)}
        for name,mask in conditions.items():g[name]=mask & ~mask.shift(fill_value=False)
        out.append(g)
    return pd.concat(out).sort_index()

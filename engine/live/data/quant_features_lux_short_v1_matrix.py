"""Exploratory 30m SHORT matrix; gap-aware, both same-bar ordering bounds.
No portfolio or claim of executable fills; use independent 1m validation later.
"""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_short_v1 as sh
from engine.live.data import quant_features_lux_horizontal_v33 as v33
from engine.live.data import quant_features_lux_horizontal_v32 as v32
from engine.live.data import quant_features_lux_horizontal_v31 as v31
VERSION='UQ_LUX_SHORT_V1_MATRIX30'; GRID=np.arange(1,21)/4

def path(b,t):
    x=b.close_ms.to_numpy();i=np.searchsorted(x,t+sh.STEP);w=b.iloc[i:i+96];n=len(w)
    if not n:return None
    bad=np.flatnonzero(w.close_ms.to_numpy()!=t+sh.STEP*np.arange(1,n+1));n=int(bad[0]) if len(bad) else n
    if not n:return None
    w=w.iloc[:n];entry=float(w.open.iloc[0]);op=w.open.to_numpy()/entry;hi=w.high.to_numpy()/entry;lo=w.low.to_numpy()/entry;cl=w.close.to_numpy()/entry
    ti=np.searchsorted(np.maximum.accumulate(-lo),-(1-GRID/100));si=np.searchsorted(np.maximum.accumulate(hi),1+GRID/100)
    return entry,n,op,cl,ti,si

def grid(p,h):
    if p is None or p[1]<h//30:return None
    entry,n,op,cl,ti,si=p;n=h//30;tp=1-GRID[:,None]/100;sl=1+GRID[None,:]/100
    ti=np.broadcast_to(ti[:,None],(20,20));si=np.broadcast_to(si[None,:],(20,20));k=np.minimum(ti,si);hit=k<n;opening=op[np.minimum(k,n-1)]
    dual=hit&(ti==si);amb=dual&(opening>tp)&(opening<sl)
    take=hit&((ti<si)|(dual&(opening<=tp)));stop=hit&~take
    raw=np.where(take,tp,np.where(stop,np.maximum(opening,sl),cl[n-1]));upper=np.where(amb,tp,raw)
    return sh.short_net(entry,entry*raw),sh.short_net(entry,entry*upper),amb

def run(a):
    p=Path(a.run);m=json.loads((p/'summary.json').read_text());pl=m['plan'];src=Path(pl['parent']);pm=json.loads((src/'summary.json').read_text())
    if m['version']!=sh.VERSION or m['phase']!='COMPLETE' or v32.hashfile(src/'summary.json')!=pl['parent_sha256']:raise ValueError('Parent mismatch')
    e=v33.checked(p,m,'events.csv.gz');q=sh.cohorts(e)[a.rule];q=q[~q.symbol.isin(v32.PILOT)] if a.population=='UNSEEN_SYMBOLS' else q;q=v31.select(q,a.cooldown)
    if q.empty:raise ValueError('No signals in selected cohort')
    sums={h:np.zeros((2,20,20)) for h in sh.v3.HORIZONS};ambs={h:np.zeros((20,20),int) for h in sums};wins={h:np.zeros((20,20),int) for h in sums};counts={h:0 for h in sums}
    for s,g in q.groupby('symbol'):
        b=sh.v1.validate(v33.checked(src,pm,s+'_bars.csv.gz'))
        for t in g.signal_ms:
            z=path(b,int(t))
            for h in sums:
                r=grid(z,h)
                if r is None:continue
                low,high,amb=r;sums[h]+=np.stack([low,high]);ambs[h]+=amb;wins[h]+=low>0;counts[h]+=1
    rows=[]
    for h,v in sums.items():
        n=counts[h]
        for i,tp in enumerate(GRID):
            for j,sl in enumerate(GRID):rows.append(dict(rule=a.rule,horizon_min=h,tp_pct=tp,sl_pct=sl,selected=len(q),evaluable=n,mean_conservative_pct=v[0,i,j]/n if n else np.nan,mean_favorable_pct=v[1,i,j]/n if n else np.nan,positive_conservative_pct=100*wins[h][i,j]/n if n else np.nan,ambiguous_bars=int(ambs[h][i,j])))
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);pd.DataFrame(rows).to_csv(out/'matrix.csv',index=False)
    v32.write_json(out/'summary.json',dict(version=VERSION,phase='COMPLETE',parent_sha256=v32.hashfile(p/'summary.json'),rule=a.rule,population=a.population,cooldown=a.cooldown,hashes={'matrix.csv':v32.hashfile(out/'matrix.csv')}));print(VERSION+'_COMPLETE',len(rows),len(q))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--rule',choices=sh.RULES,default='SHORT_B');p.add_argument('--population',choices=('ALL','UNSEEN_SYMBOLS'),default='UNSEEN_SYMBOLS');p.add_argument('--cooldown',type=int,choices=(-1,0,60,120,240),default=120);run(p.parse_args())

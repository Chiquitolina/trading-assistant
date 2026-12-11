"""Causal structure adapter: native HLL V2.1 at 30m; explicitly separate proxy TFs.
No production access. All distances use signal-close price, not fill or future prices.
"""
import numpy as np
import pandas as pd
from collections import defaultdict
from horizontal_level_lifecycle_v21 import scan_symbol, Config
from engine.live.data.rsi_pump_divergence_v2 import aggregate, valid_ohlcv
STEP=60000
TFS=(3,5,15,30,60,240)
FEATURES={}
for tf in TFS:
    pre=f'str_{"hll" if tf==30 else "proxy"}_{tf}m_'
    for k,u,formula in [('room_fav_pct','%','distance from signal close to nearest strictly separate zone edge in trade direction; containing zones excluded'),('room_adv_pct','%','distance to nearest strictly separate zone edge against trade direction; containing zones excluded'),('room_ratio','ratio','favorable / adverse room, adverse must be positive'),('active_count','count','number of active zones known at signal close'),('inside_count','count','number of active zones containing signal close')]:
        FEATURES[pre+k]=dict(family='structure_room',unit=u,formula=formula)
    if tf!=30:
        FEATURES[pre+'swing_trend']=dict(family='structure_proxy',unit='-1/0/1',formula='last two confirmed highs and lows both lower / mixed / both higher')
for k in ('defenses','losses','cross_up','cross_down','returns','reconfirmations'):
    FEATURES['str_hll_30m_near_'+k]=dict(family='hll_behavior',unit='count',formula='native HLL events at or before signal time for nearest zone, both sides combined')
FEATURES['str_hll_30m_near_age_bars']=dict(family='hll_behavior',unit='bars',formula='age of nearest HLL zone since confirmed formation')

def recent(a,i,maxlen=260):
    if i<0 or not np.isfinite(a[i,:6]).all():return np.empty((0,7))
    v=a[max(0,i-maxlen+1):i+1]; bad=np.flatnonzero(~np.isfinite(v[:,:6]).all(axis=1))
    return v[bad[-1]+1:] if len(bad) else v

def proxy_zones(a):
    # 2x2 strict pivots, confirmed only after two right closes, 5..96 bar pair separation.
    # Zones freeze at second pivot confirmation; 160-bar lifetime; no native lifecycle claim.
    cfg=Config(); n=len(a); piv=[[],[]]; zones=[]
    if n<32:return [],np.nan
    h,l,c=a[:,1],a[:,2],a[:,3]
    for k,x in enumerate((h,l)):
        for j in range(2,n-2):
            others=x[[j-2,j-1,j+1,j+2]]
            if not (x[j]>others.max() if k==0 else x[j]<others.min()):continue
            i=j+2; prior=piv[k]; price=x[j]
            if i>=32 and n-1-i<=160:
                tr=np.maximum(h[i-13:i+1]-l[i-13:i+1],np.maximum(abs(h[i-13:i+1]-c[i-14:i]),abs(l[i-13:i+1]-c[i-14:i])))
                atr=tr.mean(); tol=max(.35*atr,price*.001)
                matches=[(abs(price-p),q,p) for q,p in prior if 5<=j-q<=96 and abs(price-p)<=tol]
                if atr>0 and matches:
                    _,q,p=min(matches); center=(price+p)/2; half=max(center*.001,.35*atr,abs(price-p)/2)
                    zones.append(dict(zone_low=center-half,zone_high=center+half,center=center,origin='HIGH' if k==0 else 'LOW'))
            prior.append((j,price))
    if min(map(len,piv))<2:trend=np.nan
    else:
        d=[np.sign(p[-1][1]-p[-2][1]) for p in piv];trend=d[0] if d[0]==d[1] else 0
    return zones,trend

def distances(zones,price,side):
    if not np.isfinite(price) or price<=0:return {},None
    up=[];down=[];inside=[]
    for z in zones:
        lo,hi=z['zone_low'],z['zone_high']
        if lo<=price<=hi:inside.append(z)
        elif lo>price:up.append((lo-price,z))
        else:down.append((price-hi,z))
    u=min(up,key=lambda x:x[0]) if up else (np.nan,None); d=min(down,key=lambda x:x[0]) if down else (np.nan,None)
    near=min(inside,key=lambda z:abs(z['center']-price)) if inside else min([x for x in (u,d) if x[1] is not None],key=lambda x:x[0],default=(np.nan,None))[1]
    f,b=(u[0],d[0]) if side=='LONG' else (d[0],u[0])
    return dict(room_fav_pct=100*f/price,room_adv_pct=100*b/price,room_ratio=f/b if b>0 else np.nan,active_count=len(zones),inside_count=len(inside)),near

def native_tables(symbol,a,ends):
    good=np.isfinite(a[:,:6]).all(axis=1)
    frame=pd.DataFrame(a[good,:6],columns=['open','high','low','close','volume','quoteVolume']);frame['timestamp']=ends[good]-30*STEP
    forms,events,ends_,_=scan_symbol(symbol,frame,source='UQ_V351_RECONSTRUCTED_30M')
    end={e['level_id']:e['end_closed_ts'] for e in ends_};hist=defaultdict(list)
    for e in events:hist[e['level_id']].append(e)
    return forms,end,hist

def native_at(tables,boundary):
    forms,end,hist=tables
    return [z for z in forms if z['formation_closed_ts']<=boundary<=end[z['level_id']]]

def build_structure(events,origin,load):
    rows={};event_types={'defenses':'DEFENSE_CONFIRMED','losses':'LOSS_CONFIRMED','cross_up':'CROSS_UP','cross_down':'CROSS_DOWN','returns':'RETURN_INSIDE','reconfirmations':'LEVEL_RECONFIRMED'}
    for k,(sym,g) in enumerate(events.groupby('symbol',sort=False)):
        grid=load(sym); frames={tf:aggregate(grid,origin,tf) for tf in TFS}; a,e=frames[30]; tables=native_tables(sym,a,e)
        for ix,r in g.iterrows():
            t=int(r.close_ms); j=(t-origin)//STEP-1; row={'structure_asof_ms':t}
            if t%STEP or not 0<=j<len(grid) or not valid_ohlcv(grid[j:j+1])[0]:rows[ix]=row;continue
            price=grid[j,3];row['structure_signal_close_price']=price
            for tf,(a,e) in frames.items():
                i=int(np.searchsorted(e,t,side='right')-1); pre=f'str_{"hll" if tf==30 else "proxy"}_{tf}m_';v=recent(a,i)
                if len(v)<32:continue
                boundary=int(e[i]);row[pre+'boundary_ms']=boundary
                if tf==30:zones=native_at(tables,boundary)
                else:
                    zones,trend=proxy_zones(v);row[pre+'swing_trend']=trend
                features,near=distances(zones,price,r.direction);row.update({pre+x:y for x,y in features.items()})
                if tf==30 and near is not None:
                    lid=near['level_id'];row[pre+'near_id']=lid;row[pre+'near_age_bars']=(boundary-near['formation_closed_ts'])/ (30*STEP)
                    for name,typ in event_types.items():row[pre+'near_'+name]=sum(e['event_type']==typ and e['observed_closed_ts']<=boundary for e in tables[2][lid])
            rows[ix]=row
        if (k+1)%25==0:print(f'STRUCTURE symbols {k+1}',flush=True)
    out=pd.DataFrame.from_dict(rows,orient='index').reindex(events.index)
    for c in FEATURES:
        if c not in out:out[c]=np.nan
    return out

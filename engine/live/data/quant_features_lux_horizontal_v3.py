"""Offline activation study of immutable V2 outputs. No reference prices or orders."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_v1 import STEP,sha,validate
from engine.live.data.quant_features_lux_horizontal_v2 import VERSION as PARENT,TTL
VERSION='UQ_LUX_HORIZONTAL_V3'
HORIZONS=(30,60,120,240,480,720,1440,2880)
FEE_BPS=4.; SLIP_BPS=1.

def features(x):
    """Closed bars through the PRE cutoff only; gaps handled by caller."""
    out={}
    for h in (1,2,4,6,12,24,48):
        n=h*2; w=x.iloc[-(n+1):]; c=w.close.to_numpy()
        ok=len(c)==n+1
        out[f'return_{h}h_pct']=100*(c[-1]/c[0]-1) if ok else np.nan
        travel=np.abs(np.diff(c)).sum()
        out[f'efficiency_{h}h']=abs(c[-1]-c[0])/travel if ok and travel>0 else np.nan
        out[f'range_{h}h_pct']=100*(w.iloc[1:].high.max()/w.iloc[1:].low.min()-1) if ok else np.nan
        out[f'drawdown_{h}h_pct']=100*np.min(c/np.maximum.accumulate(c)-1) if ok else np.nan
        out[f'recovery_{h}h_pct']=100*(c[-1]/c.min()-1) if ok else np.nan
    return out

def outcome(b,i,h,fee=FEE_BPS,slip=SLIP_BPS):
    n=h//30; w=b.iloc[i+1:i+1+n]; t=int(b.close_ms.iloc[i]);r=dict(horizon_min=h,entry_ms=t,exit_ms=t+n*STEP,status='CENSORED',entry=np.nan,exit=np.nan,gross_pct=np.nan,net_pct=np.nan,mfe_pct=np.nan,mae_pct=np.nan)
    if len(w)!=n or not np.array_equal(w.close_ms.to_numpy(),t+STEP*np.arange(1,n+1)):return r
    e=float(w.open.iloc[0]);z=float(w.close.iloc[-1]);net=z*(1-slip/10000)*(1-fee/10000)/(e*(1+slip/10000)*(1+fee/10000))-1
    return dict(r,status='OK',entry=e,exit=z,gross_pct=100*(z/e-1),net_pct=100*net,mfe_pct=100*(w.high.max()/e-1),mae_pct=100*(w.low.min()/e-1))

def study(symbol,b,d,a,ttl=TTL,fee=FEE_BPS,slip=SLIP_BPS):
    b=validate(b);d=d.sort_values('asof_ms');a=a.sort_values(['signal_ms','high','memory_id']); mem={};events=[];members=[];post=[];begin=0
    ds={int(t):g for t,g in d.groupby('asof_ms',sort=False)}; acts={int(t):g for t,g in a.groupby('signal_ms',sort=False)}
    if not set(acts)<=set(b.close_ms):raise ValueError('Activation timestamp missing')
    if not set(ds)<=set(b.close_ms) or (d.known_ms>d.asof_ms).any() or (d.first_seen_ms>d.asof_ms).any():raise ValueError('Invalid detection time')
    for i,r in enumerate(b.itertuples(index=False)):
        t=int(r.close_ms); gap=i==0 or t-int(b.close_ms.iloc[i-1])!=STEP
        if gap:begin=i;mem={}
        if t in acts:
            if gap:raise ValueError('Activation across gap')
            g=acts[t];p=float(b.close.iloc[i-1]);prior=t-STEP
            if g.memory_id.duplicated().any() or not (g.asof_ms==prior).all():raise ValueError('Invalid activation identity')
            expected={mid for mid,z in mem.items() if p<=z['high'] and r.close>z['high']}
            if expected!=set(g.memory_id):raise ValueError('V2 activation mismatch')
            chosen=g.iloc[-1]; eid=f'{symbol}:{t}'; fam=set(); anchor_union=set()
            for row in g.itertuples(index=False):
                z=mem[row.memory_id]
                if not np.allclose([row.center,row.low,row.high],[z['center'],z['low'],z['high']],rtol=1e-10,atol=0):raise ValueError('Geometry mismatch')
                if int(row.first_seen_ms)!=z['first'] or int(row.last_seen_ms)!=z['last']:raise ValueError('Memory time mismatch')
                fam.update(z['families']);anchor_union.update(z['anchors'])
                members.append(dict(event_id=eid,symbol=symbol,signal_ms=t,memory_id=row.memory_id,center=row.center,low=row.low,high=row.high,first_seen_ms=z['first'],last_seen_ms=z['last'],families='|'.join(sorted(z['families'])),anchors=len(z['anchors']),rank_pre=row.rank_pre,age_hours=(prior-z['first'])/3600000,distance_pre_pct=100*(row.center/p-1),penetration_pct=100*(r.close/row.high-1)))
            z=mem[chosen.memory_id]; above=[v['low'] for v in mem.values() if v['low']>r.close]; h=b.iloc[max(begin,i-20):i].quote_volume
            vr=float(r.quote_volume/h.median()) if len(h)==20 and h.median()>0 else np.nan
            if not np.allclose(g.volume_ratio.to_numpy(dtype=float),vr,equal_nan=True):raise ValueError('Volume mismatch')
            e=dict(event_id=eid,symbol=symbol,signal_ms=t,asof_ms=prior,levels=len(g),families='|'.join(sorted(fam)),physical_anchor_times=len(anchor_union),focus_id=chosen.memory_id,focus_center=chosen.center,focus_low=chosen.low,focus_high=chosen.high,focus_first_seen_ms=z['first'],focus_last_seen_ms=z['last'],focus_families='|'.join(sorted(z['families'])),focus_anchors=len(z['anchors']),focus_age_hours=(prior-z['first'])/3600000,focus_distance_pre_pct=100*(chosen.center/p-1),pre_close=p,signal_close=r.close,signal_return_pct=100*(r.close/p-1),penetration_pct=100*(r.close/chosen.high-1),volume_ratio=vr,room_pct=100*(min(above)/r.close-1) if above else np.nan,room_known=bool(above),memory_count_pre=len(mem))
            e.update(features(b.iloc[begin:i])); events.append(e)
            for hz in HORIZONS:post.append(dict(event_id=eid,symbol=symbol,signal_ms=t,**outcome(b,i,hz,fee,slip)))
        elif not gap and any(float(b.close.iloc[i-1])<=z['high'] and r.close>z['high'] for z in mem.values()):raise ValueError('Missing V2 activation')
        mem={k:z for k,z in mem.items() if t-z['last']<=ttl}
        if t in ds:
            for row in ds[t].itertuples(index=False):
                if row.memory_id not in mem:mem[row.memory_id]=dict(center=row.center,low=row.low,high=row.high,first=int(row.first_seen_ms),last=t,families=set(),anchors=set())
                z=mem[row.memory_id];z['last']=t;z['families'].add(row.family);z['anchors'].update(json.loads(row.anchor_times))
    return pd.DataFrame(events),pd.DataFrame(members),pd.DataFrame(post)

def statistics(e,o):
    x=o.merge(e[['event_id','volume_ratio']],on='event_id',validate='many_to_one');x['volume_bin']=pd.cut(x.volume_ratio,[-np.inf,1,2,4,8,np.inf],labels=['<1x','1–2x','2–4x','4–8x','>=8x'],right=False).astype(object).fillna('UNKNOWN');out=[]
    for scope,q in [('ALL',x)]+list(x.groupby('symbol')):
        for (h,bin_),g in pd.concat([q,q.assign(volume_bin='ALL')]).groupby(['horizon_min','volume_bin']):
            k=g[g.status=='OK'];out.append(dict(scope=scope,horizon_min=h,volume_bin=bin_,n=len(g),evaluable=len(k),censored=len(g)-len(k),net_mean_pct=k.net_pct.mean(),net_median_pct=k.net_pct.median(),positive_pct=100*(k.net_pct>0).mean(),mfe_median_pct=k.mfe_pct.median(),mae_median_pct=k.mae_pct.median()))
    return pd.DataFrame(out)

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);p.add_argument('--fee',type=float,default=FEE_BPS);p.add_argument('--slip',type=float,default=SLIP_BPS);a=p.parse_args();src=Path(a.run);out=Path(a.out);m=json.loads((src/'summary.json').read_text())
    if m.get('version')!=PARENT or m.get('phase')!='COMPLETE':raise ValueError('Complete V2 required')
    if not np.isfinite([a.fee,a.slip]).all() or not 0<=a.fee<10000 or not 0<=a.slip<10000:raise ValueError('Invalid costs')
    for name,digest in m['hashes'].items():
        if sha(src/name)!=digest:raise ValueError('Hash mismatch '+name)
    out.mkdir(parents=True,exist_ok=False);res=dict(version=VERSION,phase='COMPLETE',source_v2=str(src),source_manifest_sha256=sha(src/'summary.json'),fee_bps=a.fee,slip_bps=a.slip,horizons=HORIZONS,symbols={},hashes={});ee=[];mm=[];oo=[]
    def save(name,f):
        f.to_csv(out/name,index=False,compression='gzip' if name.endswith('.gz') else None);res['hashes'][name]=sha(out/name)
    for s in m['symbols']:
        b,d,k=[pd.read_csv(src/f'{s}_{n}.csv.gz') for n in ('bars','detections','activations')];e,j,o=study(s,b,d,k,ttl=int(m['ttl_hours']*3600000),fee=a.fee,slip=a.slip)
        if len(j)!=len(k) or len(e)!=k.signal_ms.nunique():raise ValueError('Reconciliation failed')
        if not e.empty:ee.append(e);mm.append(j);oo.append(o)
        save(f'{s}_bars.csv.gz',b);res['symbols'][s]=dict(events=len(e),members=len(j));print('LUX V3',s,res['symbols'][s],flush=True)
    if not ee:raise ValueError('No activations')
    e,j,o=map(lambda q:pd.concat(q,ignore_index=True),(ee,mm,oo));save('events.csv.gz',e);save('members.csv.gz',j);save('outcomes.csv.gz',o);save('stats.csv',statistics(e,o));(out/'summary.json').write_text(json.dumps(res,indent=2));print('UQ_LUX_HORIZONTAL_V3_COMPLETE',flush=True)
if __name__=='__main__':main()

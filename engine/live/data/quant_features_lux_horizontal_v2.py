"""Offline causal horizontal memory research. Independent from Lux; no orders."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_v1 import STEP, validate, sha, ms, utc, LCOLS
VERSION='UQ_LUX_HORIZONTAL_V2'
TTL=168*3600000
REFS={'CTRUSDT':(.0158,'2026-12-12 04:30'),'PONSUSDT':(.1367,'2026-12-12 01:00'),'TRADOORUSDT':(.6127,'2026-12-11 16:00'),'DYMUSDT':(.00843,'2026-12-06 12:00')}
DCOLS=LCOLS+['segment_ms','memory_id','first_seen_ms']
ACOLS=['signal_ms','asof_ms','memory_id','first_seen_ms','last_seen_ms','center','low','high','families','rank_pre','distance_pct','close','volume_ratio']
MCOLS=['memory_id','first_seen_ms','last_seen_ms','center','low','high','families','anchors','distance_pct','rank','near','current']
def pivots(x,side):
    v=x.high.to_numpy() if side=='HIGH' else x.low.to_numpy();t=x.close_ms.to_numpy()
    if len(v)<5:return []
    z=v[2:-2];other=(v[:-4],v[1:-3],v[3:-1],v[4:]);op=np.greater if side=='HIGH' else np.less
    mask=np.logical_and.reduce([op(z,a) for a in other]);idx=np.flatnonzero(mask)+2
    return [(int(t[i]),float(v[i]),int(t[i+2])) for i in idx]

def snapshot(x,tol=.0035):
    """x contains only closed contiguous PRE bars; reference price is never an input."""
    if len(x)<24:return []
    t=int(x.close_ms.iloc[-1]);p=float(x.close.iloc[-1]);out=[]
    def add(family,center,anchors):
        a=sorted(anchors); lo=center*(1-tol/2);hi=center*(1+tol/2)
        # No distance restriction: operational proximity is a separate view.
        
        out.append(dict(asof_ms=t,family=family,center=center,low=lo,high=hi,first_anchor_ms=a[0][0],last_anchor_ms=a[-1][0],known_ms=max(k[2] for k in a),anchors=len(a),anchor_times=json.dumps([k[0] for k in a]),distance_pct=100*(center/p-1)))
    # Range ceilings, ending at this close; can be used only on subsequent bars.
    for h in (12,24,48,72,168):
        n=h*2
        if len(x)<n:continue
        w=x.iloc[-n:];r=w.loc[w.high.idxmax()];c=float(r.high)
        add(f'RANGE_HIGH_{h}H',c,[(int(r.close_ms),c,int(r.close_ms))])
    for side in ('HIGH','LOW'):
        ps=pivots(x,side)
        # Complete-link clusters of confirmed physical pivots; non-overlap in time >= 4 bars.
        groups=[]
        for a in sorted(ps,key=lambda z:(z[1],z[0])):
            if groups and a[1]/groups[-1][0][1]-1<=tol:groups[-1].append(a)
            else:groups.append([a])
        for g in groups:
            a=[]
            for k in sorted(g):
                if not a or k[0]-a[-1][0]>=4*STEP:a.append(k)
            if len(a)<2:continue
            c=float(np.median([k[1] for k in a]))
            if side=='LOW':
                # Former support: at least one close beneath band after last anchor confirmation.
                if not (x.loc[x.close_ms.ge(a[-1][2]),'close']<c*(1-tol/2)).any():continue
            add('PIVOT_HIGH_CLUSTER' if side=='HIGH' else 'LOST_SUPPORT_RECLAIM',c,a)
    # Independent exploratory family: pivot clusters of closing prices, not wicks.
    y=x.copy();y['high']=y['low']=y.close
    hi=pivots(y,'HIGH');lo=pivots(y,'LOW')
    for name,ps in [('CLOSE_HIGH_CLUSTER',hi),('CLOSE_LOW_CLUSTER',lo),('CLOSE_MIXED_CLUSTER',hi+lo)]:
        groups=[]
        for k in sorted(ps,key=lambda z:(z[1],z[0])):
            if groups and k[1]/groups[-1][0][1]-1<=tol:groups[-1].append(k)
            else:groups.append([k])
        for g in groups:
            a=[]
            for k in sorted(g):
                if not a or k[0]-a[-1][0]>=4*STEP:a.append(k)
            if len(a)<2:continue
            if name=='CLOSE_MIXED_CLUSTER' and not (any(k in hi for k in a) and any(k in lo for k in a)):continue
            add(name,float(np.median([k[1] for k in a])),a)
    # Rank for inspection only, deterministic and independent of red reference.
    out.sort(key=lambda r:(abs(r['distance_pct']),-r['anchors'],r['family'],r['center']))
    for i,r in enumerate(out,1):r['rank']=i
    return out

def _key(c):return float(format(float(c),'.15g'))
def _rank(mem,p):return sorted(mem.values(),key=lambda r:(abs(r['center']/p-1),r['first_seen_ms'],r['center']))

def scan(f,ttl=TTL):
    f=validate(f);mem={};det=[];acts=[];begin=0
    for i,r in enumerate(f.itertuples(index=False)):
        t=int(r.close_ms)
        if i and t-int(f.close_ms.iloc[i-1])!=STEP:begin=i;mem={}
        if i>begin:
            prior=int(f.close_ms.iloc[i-1]);p=float(f.close.iloc[i-1]);hist=f.iloc[max(begin,i-20):i].quote_volume
            vr=float(r.quote_volume/hist.median()) if len(hist)==20 and hist.median()>0 else np.nan
            for rank,a in enumerate(_rank(mem,p),1):
                if p<=a['high'] and r.close>a['high']:
                    acts.append(dict(signal_ms=t,asof_ms=prior,memory_id=a['memory_id'],first_seen_ms=a['first_seen_ms'],last_seen_ms=a['last_seen_ms'],center=a['center'],low=a['low'],high=a['high'],families='|'.join(sorted(a['families'])),rank_pre=rank,distance_pct=100*(a['center']/p-1),close=r.close,volume_ratio=vr))
        mem={k:a for k,a in mem.items() if t-a['last_seen_ms']<=ttl}
        for a in snapshot(f.iloc[max(begin,i-335):i+1]):
            k=_key(a['center'])
            if k not in mem:
                mem[k]=dict(memory_id=f'{int(f.close_ms.iloc[begin])}:{t}:{k:.15g}',first_seen_ms=t,center=a['center'],low=a['low'],high=a['high'],families=set(),last_seen_ms=t)
            z=mem[k];z['families'].add(a['family']);z['last_seen_ms']=t
            det.append(dict(a,segment_ms=int(f.close_ms.iloc[begin]),memory_id=z['memory_id'],first_seen_ms=z['first_seen_ms']))
    return pd.DataFrame(det,columns=DCOLS),pd.DataFrame(acts,columns=ACOLS)

def memory_at(d,b,cut,ttl=TTL):
    b=b[b.close_ms<=cut];out=[]
    if b.empty:return pd.DataFrame(columns=MCOLS)
    gaps=b.close_ms.diff().ne(STEP);seg=int(b.loc[gaps,'close_ms'].iloc[-1]);p=float(b.close.iloc[-1]);cut=int(b.close_ms.iloc[-1])
    q=d[(d.segment_ms==seg)&(d.asof_ms<=cut)]
    for mid,g in q.groupby('memory_id',sort=False):
        last=int(g.asof_ms.max())
        if cut-last>ttl:continue
        a=g.iloc[0];c=float(a.center);dist=100*(c/p-1)
        anchors={t for raw in g.anchor_times for t in json.loads(raw)}
        out.append(dict(memory_id=mid,first_seen_ms=int(a.first_seen_ms),last_seen_ms=last,center=c,low=float(a.low),high=float(a.high),families='|'.join(sorted(set(g.family))),anchors=len(anchors),distance_pct=dist,near=-1<=dist<=8,current=last==cut))
    out.sort(key=lambda r:(abs(r['distance_pct']),r['first_seen_ms'],r['center']))
    for i,r in enumerate(out,1):r['rank']=i
    return pd.DataFrame(out,columns=MCOLS)

def compare(q,ref):
    q=q.copy();q['error_pct']=100*(q.center/ref-1).abs();q['in_band']=q.low.le(ref)&q.high.ge(ref);return q.sort_values(['error_pct','rank'])

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);a=p.parse_args();src=Path(a.run);out=Path(a.out)
    m=json.loads((src/'summary.json').read_text())
    if m.get('version')!='UQ_LUX_HORIZONTAL_V1' or m.get('phase') not in ('COMPLETE','PARTIAL'):raise ValueError('Se requiere corrida V1')
    for name,digest in m['hashes'].items():
        if sha(src/name)!=digest:raise ValueError('Hash mismatch '+name)
    out.mkdir(parents=True,exist_ok=False);res=dict(version=VERSION,phase='COMPLETE',source_v1=str(src),source_manifest_sha256=sha(src/'summary.json'),tol=.0035,ttl_hours=168,symbols={},hashes={})
    for s in m['symbols']:
        b=validate(pd.read_csv(src/f'{s}_bars.csv.gz'));d,k=scan(b)
        for n,f in [('bars',b),('detections',d),('activations',k)]:
            name=f'{s}_{n}.csv.gz';f.to_csv(out/name,index=False,compression='gzip');res['hashes'][name]=sha(out/name)
        res['symbols'][s]=dict(bars=len(b),detections=len(d),memory_ids=int(d.memory_id.nunique()),activation_rows=len(k),activation_instants=int(k.signal_ms.nunique()))
        print('LUX V2',s,res['symbols'][s],flush=True)
    (out/'summary.json').write_text(json.dumps(res,indent=2));print('UQ_LUX_HORIZONTAL_V2_COMPLETE',flush=True)
if __name__=='__main__':main()

"""Independent horizontal reference study. Public OHLCV only; no order APIs."""
import argparse
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request
import numpy as np
import pandas as pd

VERSION='UQ_LUX_HORIZONTAL_V1'
STEP=1800000
SYMBOLS=('CTRUSDT','PONSUSDT','TRADOORUSDT','DYMUSDT')
REFS={'CTRUSDT':(.058,'2026-12-12 05:00'), 'PONSUSDT':(.1367,'2026-12-12 05:30'), 'TRADOORUSDT':(.6127,'2026-12-11 16:00'), 'DYMUSDT':(.008430,'2026-12-06 12:00')}
COLS=['close_ms','open','high','low','close','volume','quote_volume']
LCOLS=['asof_ms','family','center','low','high','first_anchor_ms','last_anchor_ms','known_ms','anchors','anchor_times','distance_pct','rank']
BCOLS=['signal_ms','asof_ms','family','center','low','high','rank','close','volume_ratio']

def ms(s): return int(pd.to_datetime(s,utc=True).timestamp()*1000)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def utc(t): return pd.to_datetime(t,unit='ms',utc=True)

def validate(f):
    f=f[COLS].copy().sort_values('close_ms').reset_index(drop=True)
    if f.empty: raise ValueError('Sin velas')
    for c in COLS: f[c]=pd.to_numeric(f[c],errors='raise')
    if not np.isfinite(f.to_numpy()).all() or f.close_ms.duplicated().any() or (f.close_ms%STEP!=0).any(): raise ValueError('Velas inválidas o duplicadas')
    if (f[['open','high','low','close']]<=0).any().any() or (f[['volume','quote_volume']]<0).any().any() or (f.high<f[['open','close','low']].max(axis=1)).any() or (f.low>f[['open','close','high']].min(axis=1)).any(): raise ValueError('OHLC inválido')
    f.close_ms=f.close_ms.astype('int64');return f

def download(symbol,start,end):
    rows=[]; cursor=start
    while cursor<end:
        q=urlencode(dict(symbol=symbol,interval='30m',startTime=cursor,endTime=end-1,limit=500))
        req=Request('https://fapi.binance.com/fapi/v1/klines?'+q,headers={'User-Agent':'UQ-Research/1.0'})
        with urlopen(req,timeout=25) as r: data=json.load(r)
        if not isinstance(data,list):raise ValueError(str(data))
        if not data:break
        for k in data:
            o=int(k[0]); c=int(k[6])+1
            if c!=o+STEP:raise ValueError('Duración inesperada')
            if start<=o and c<=end:rows.append([c,*map(float,k[1:6]),float(k[7])])
        nxt=int(data[-1][0])+STEP
        if nxt<=cursor:raise ValueError('Paginación sin avance')
        cursor=nxt;time.sleep(.25)
    return validate(pd.DataFrame(rows,columns=COLS))

def pivots(x,side):
    # Strict unique 2+2; known at close of second right bar, never at pivot time.
    v=x.high.to_numpy() if side=='HIGH' else x.low.to_numpy();t=x.close_ms.to_numpy();res=[]
    for i in range(2,len(v)-2):
        a=v[i-2:i+3]
        if (v[i]>np.delete(a,2)).all() if side=='HIGH' else (v[i]<np.delete(a,2)).all():res.append((int(t[i]),float(v[i]),int(t[i+2])))
    return res

def snapshot(x,tol=.0035):
    """x contains only closed contiguous PRE bars; reference price is never an input."""
    if len(x)<24:return []
    t=int(x.close_ms.iloc[-1]);p=float(x.close.iloc[-1]);out=[]
    def add(family,center,anchors):
        a=sorted(anchors); lo=center*(1-tol/2);hi=center*(1+tol/2)
        # Only candidate upside levels near price (within 8% above, 1% below).
        if not -.01<=center/p-1<=.08:return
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
    # Rank for inspection only, deterministic and independent of red reference.
    out.sort(key=lambda r:(abs(r['distance_pct']),-r['anchors'],r['family'],r['center']))
    for i,r in enumerate(out,1):r['rank']=i
    return out

def scan(f):
    f=validate(f);levels=[];breaks=[];prev=[];begin=0
    for i,r in enumerate(f.itertuples(index=False)):
        if i and r.close_ms-int(f.close_ms.iloc[i-1])!=STEP:begin=i;prev=[]
        if prev and i>begin:
            p=float(f.close.iloc[i-1]);hist=f.iloc[max(begin,i-20):i].quote_volume
            vr=float(r.quote_volume/hist.median()) if len(hist)==20 and hist.median()>0 else np.nan
            for a in prev:
                if p<=a['high'] and r.close>a['high']:
                    breaks.append(dict(signal_ms=r.close_ms,asof_ms=a['asof_ms'],family=a['family'],center=a['center'],low=a['low'],high=a['high'],rank=a['rank'],close=r.close,volume_ratio=vr))
        prev=snapshot(f.iloc[max(begin,i-335):i+1]);levels.extend(prev)
    return pd.DataFrame(levels,columns=LCOLS),pd.DataFrame(breaks,columns=BCOLS)

def compare(levels,cut,ref):
    q=levels[levels.asof_ms.eq(cut)].copy()
    if q.empty:return q.assign(error_pct=pd.Series(dtype=float),in_band=pd.Series(dtype=bool))
    q['error_pct']=100*(q.center/ref-1).abs();q['in_band']=(q.low<=ref)&(q.high>=ref)
    return q.sort_values(['error_pct','rank'])

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);p.add_argument('--start',default='2026-11-25');p.add_argument('--end',default='2026-12-13');p.add_argument('--input-dir',help='Optional CSV <symbol>.csv with canonical closed UTC OHLCV columns');a=p.parse_args()
    start=ms(a.start);end=min(ms(a.end),int(time.time()*1000)//STEP*STEP)
    if start%STEP or end<=start:raise ValueError('Rango inválido')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);manifest=dict(version=VERSION,phase='COMPLETE',start_ms=start,end_ms=end,source='local CSV' if a.input_dir else 'Binance USD-M public klines',symbols={},errors={},hashes={})
    for s in SYMBOLS:
        try:
            f=validate(pd.read_csv(Path(a.input_dir)/f'{s}.csv')) if a.input_dir else download(s,start,end)
            f=validate(f[(f.close_ms>start)&(f.close_ms<=end)])
            lev,br=scan(f)
            for n,d in [('bars',f),('levels',lev),('breaks',br)]:
                name=f'{s}_{n}.csv.gz';d.to_csv(out/name,index=False,compression='gzip');manifest['hashes'][name]=sha(out/name)
            manifest['symbols'][s]=dict(bars=len(f),levels=len(lev),breaks=len(br),expected=(end-start)//STEP,first_ms=int(f.close_ms.min()),last_ms=int(f.close_ms.max()))
            print('LUX',s,manifest['symbols'][s],flush=True)
        except Exception as e:
            manifest['errors'][s]=str(e);print('LUX ERROR',s,str(e),flush=True)
    manifest['phase']='COMPLETE' if len(manifest['symbols'])==len(SYMBOLS) else 'PARTIAL' if manifest['symbols'] else 'FAILED'
    (out/'summary.json').write_text(json.dumps(manifest,indent=2));print('UQ_LUX_HORIZONTAL_'+manifest['phase'],flush=True)
    if not manifest['symbols']:raise SystemExit(1)
if __name__=='__main__':main()

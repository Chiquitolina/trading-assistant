"""Verified archives, reproducible fixed panel. No credentials, no production."""
import argparse, concurrent.futures as cf, hashlib, io, json, time, zipfile, threading
from pathlib import Path
from urllib.parse import quote
import urllib.request, urllib.error
import numpy as np
import pandas as pd
P=Path(__file__).parent
BASE='https://data.binance.vision/data/futures/um'
MONTHS=['2026-09','2026-10','2026-11']
DAYS=pd.date_range('2026-12-01','2026-12-28').strftime('%Y-%m-%d').tolist()
COLS=['time','open','high','low','close','volume','close_time','quote','trades','taker_base','taker_quote','ignore']
local=threading.local()
def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url,timeout=40) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            if i==3:raise
            time.sleep(1.5**i)
        except Exception:
            if i==3:raise
            time.sleep(1.5**i)
def read_zip(b,period):
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        assert len(z.namelist())==1
        with z.open(z.namelist()[0]) as f:
            first=f.readline()
        with z.open(z.namelist()[0]) as f:
            d=pd.read_csv(f,header=None,names=COLS,skiprows=int(not first.split(b',')[0].isdigit()))
    t=d.time.to_numpy();a=d[['open','high','low','close','volume','quote','trades','taker_base','taker_quote']].to_numpy(float)
    o,h,l,c,v,q,n,tb,tq=a.T
    begin=pd.Timestamp(period+('-01' if len(period)==7 else ''),tz='UTC');end=begin+(pd.offsets.MonthBegin(1) if len(period)==7 else pd.Timedelta(days=1))
    assert len(d)>0 and np.isfinite(a).all() and np.issubdtype(t.dtype,np.integer) and (t%60000==0).all() and (d.close_time==t+59999).all()
    assert (t>=begin.value//10**6).all() and (t<end.value//10**6).all() and (np.diff(t)>0).all()
    assert (l>0).all() and ((h>=np.maximum(o,c))&(l<=np.minimum(o,c))).all()
    assert (a[:,4:]>=0).all() and (tb<=v+1e-7*np.maximum(v,1)).all() and (tq<=q+1e-7*np.maximum(q,1)).all()
    return d,dict(rows=len(d),expected=int((end-begin).total_seconds()/60),gaps=int((np.diff(t)!=60000).sum()),first=int(t[0]),last=int(t[-1]),zero_trade=int((n==0).sum()))
def acquire(root,s,p):
    path=root/'raw'/('symbol='+s)/('period='+p)/'data.parquet'
    mark=root/'audit'/s/(p+'.json');mark.parent.mkdir(parents=True,exist_ok=True)
    if mark.exists():
        r=json.loads(mark.read_text())
        if r['status']=='absent' or (r['status']=='verified' and path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==r['parquet_sha256']):return r
    url=f"{BASE}/{'monthly' if len(p)==7 else 'daily'}/klines/{quote(s,safe='')}/1m/{quote(s,safe='')}-1m-{p}.zip"
    r=dict(symbol=s,period=p,url=url)
    try:
        b=get(url)
        if b is None:r['status']='absent'
        else:
            ck=get(url+'.CHECKSUM')
            if ck is None:raise ValueError('checksum missing')
            sha=hashlib.sha256(b).hexdigest()
            if ck.decode().split()[0]!=sha:raise ValueError('SHA256 mismatch')
            d,meta=read_zip(b,p);path.parent.mkdir(parents=True,exist_ok=True)
            tmp=path.with_suffix('.tmp');d.to_parquet(tmp,index=False,compression='zstd');tmp.replace(path)
            r.update(meta,status='verified',sha256=sha,parquet_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    except Exception as e:r.update(status='error',error=repr(e))
    tmp=mark.with_suffix('.tmp');tmp.write_text(json.dumps(r));tmp.replace(mark)
    return r
def main():
    a=argparse.ArgumentParser();a.add_argument('--root',type=Path,required=True);a.add_argument('--scope',choices=['panel','fallback','full'],default='panel');a.add_argument('--workers',type=int,default=48);args=a.parse_args()
    u=json.loads((P/'universe.json').read_text());syms=u[args.scope]
    # prioritize fixed fallback, then remaining panel; every requested asset-period audited.
    order=[(s,p) for s in syms for p in MONTHS+DAYS]
    counts={}
    with cf.ThreadPoolExecutor(args.workers) as ex:
        fs=[ex.submit(acquire,args.root,s,p) for s,p in order]
        for i,f in enumerate(cf.as_completed(fs),1):
            r=f.result();counts[r['status']]=counts.get(r['status'],0)+1
            if i%20==0 or i==len(fs):print(i,len(fs),counts,flush=True)
if __name__=='__main__':main()

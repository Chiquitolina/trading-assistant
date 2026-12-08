"""Optional executed-trade footprint. Binance USD-M daily aggTrades; NOT resting L2.
Reads local checked archives only in inspector. Network is explicit CLI download.
"""
import argparse, datetime as dt, hashlib, json, os, shutil, urllib.request, urllib.parse, zipfile
from pathlib import Path
import numpy as np
import pandas as pd
DAY=86400000
URL='https://data.binance.vision/data/futures/um/daily/aggTrades'

def daystr(ms):return dt.datetime.fromtimestamp(ms/1000,dt.timezone.utc).strftime('%Y-%m-%d')
def dayms(day):return int(dt.datetime.strptime(day,'%Y-%m-%d').replace(tzinfo=dt.timezone.utc).timestamp()*1000)
def paths(root,symbol,day):
    if not symbol or symbol in ('.','..') or not all(c.isalnum() or c in '_-' for c in symbol):raise ValueError('Invalid symbol')
    dayms(day);p=Path(root)/symbol/f'{symbol}-aggTrades-{day}.zip';return p,p.with_name(p.name+'.CHECKSUM')
def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for buf in iter(lambda:f.read(1024*1024),b''):h.update(buf)
    return h.hexdigest()
def verify(p,c):
    fields=c.read_text().strip().split()
    if len(fields)!=2 or len(fields[0])!=64 or fields[1].lstrip('*')!=p.name or digest(p)!=fields[0].lower():raise ValueError('Archive checksum mismatch: '+p.name)
    return fields[0].lower()

def download(root,symbol,start,end,max_mib=1024):
    lo,hi=dayms(start),dayms(end)
    if not 0<=hi-lo<=6*DAY or not 1<=max_mib<=8192:raise ValueError('1–7 days inclusive; max 8192 MiB per command')
    budget=max_mib*1024**2
    for ms in range(lo,hi+1,DAY):
        p,c=paths(root,symbol,daystr(ms));p.parent.mkdir(parents=True,exist_ok=True)
        if p.exists() and c.exists():verify(p,c);print('EXISTS',p,flush=True);continue
        if p.exists() or c.exists():raise ValueError('Incomplete existing archive; inspect '+str(p))
        url=URL+'/'+urllib.parse.quote(symbol,safe='')+'/'+urllib.parse.quote(p.name,safe='');tmp=p.with_suffix('.part');ct=c.with_suffix('.tmp')
        try:
            with urllib.request.urlopen(url+'.CHECKSUM',timeout=30) as f:ct.write_bytes(f.read(4096))
            with urllib.request.urlopen(url,timeout=60) as f,tmp.open('wb') as o:
                for buf in iter(lambda:f.read(1024*1024),b''):
                    budget-=len(buf)
                    if budget<0 or shutil.disk_usage(p.parent).free<5*1024**3:raise RuntimeError('Download budget or disk reserve exceeded')
                    o.write(buf)
            # verify using canonical name from checksum before publishing
            fields=ct.read_text().strip().split()
            if len(fields)!=2 or fields[1].lstrip('*')!=p.name or digest(tmp)!=fields[0].lower():raise ValueError('Download checksum mismatch')
            with zipfile.ZipFile(tmp) as z:
                if len(z.namelist())!=1 or z.testzip() is not None:raise ValueError('Invalid ZIP')
            os.replace(tmp,p);os.replace(ct,c);print('DOWNLOADED',p,flush=True)
        finally:
            tmp.unlink(missing_ok=True);ct.unlink(missing_ok=True)

def chunks(p):
    with zipfile.ZipFile(p) as z:
        names=z.namelist()
        if len(names)!=1 or not names[0].endswith('.csv'):raise ValueError('Unexpected archive format')
        with z.open(names[0]) as f:
            # positional Binance USD-M format: agg id, price, qty, first id, last id, ms, buyer maker
            first=f.readline().decode('utf-8-sig').strip().split(',');header=not first[0].isdigit()
            if len(first)!=7 or (header and (first[1].lower()!='price' or first[-1].lower().replace('_','')!='isbuyermaker')):raise ValueError('Unexpected aggTrades columns')
        with z.open(names[0]) as f:
            yield from pd.read_csv(f,header=None,skiprows=int(header),names=['id','price','qty','first','last','ms','maker'],chunksize=200000,dtype={'id':'int64','price':'float64','qty':'float64','first':'int64','last':'int64','ms':'int64','maker':'str'})

def footprint(root,symbol,b,t,tf,levels=12,tolerance=.01):
    """At most 30 consecutive candles. Time bins [open, close); fixed within-candle price buckets.
    Exclude any candle with missing archive, invalid data, price range or quote-volume mismatch.
    Checksum verifies bytes, not perfect trade coverage; reconciliation is explicitly approximate.
    """
    b=np.asarray(b);t=np.asarray(t,dtype='int64');step=int(tf)*60000
    if not 1<=len(t)<=30 or not 2<=levels<=24 or len(b)!=len(t) or np.any(np.diff(t)!=step):raise ValueError('Select 1–30 contiguous candles, 2–24 levels')
    start=int(t[0]-step);end=int(t[-1]);n=len(t);buy=np.zeros((n,levels));sell=buy.copy();observed=np.zeros(n);bad=np.zeros(n,bool);missing=np.zeros(n,bool);count=np.zeros(n,int)
    lows=b[:,2];highs=b[:,1];width=(highs-lows)/levels;covered=[];unavailable=[]
    for d in range(start//DAY*DAY,(end-1)//DAY*DAY+DAY,DAY):
        day=daystr(d);p,c=paths(root,symbol,day);overlap=(t>d)&(t-step<d+DAY)
        if not p.exists() or not c.exists():missing|=overlap;unavailable.append(day);continue
        verify(p,c);covered.append(day);last_id=None
        for x in chunks(p):
            if x.empty:continue
            ids=x.id.to_numpy();ms=x.ms.to_numpy();price=x.price.to_numpy();qty=x.qty.to_numpy();maker=x.maker.str.lower()
            if (np.diff(ids)<=0).any() or (last_id is not None and ids[0]<=last_id) or not maker.isin(['true','false']).all() or not np.isfinite(price*qty).all() or (price<=0).any() or (qty<=0).any() or (ms<d).any() or (ms>=d+DAY).any():raise ValueError('Invalid trades in '+p.name)
            last_id=ids[-1];m=(ms>=start)&(ms<end);idx=((ms[m]-start)//step).astype(int);pr=price[m];quote=pr*qty[m];mk=maker.to_numpy()[m]=='true'
            if not len(idx):continue
            np.add.at(observed,idx,quote);np.add.at(count,idx,1)
            valid=np.isfinite(lows[idx])&np.isfinite(highs[idx])&(pr>=lows[idx]*(1-1e-8))&(pr<=highs[idx]*(1+1e-8));bad[idx[~valid]]=True
            idx=idx[valid];pr=pr[valid];quote=quote[valid];mk=mk[valid]
            bins=np.floor(np.divide(pr-lows[idx],width[idx],out=np.zeros(len(idx)),where=width[idx]>0)).astype(int).clip(0,levels-1)
            np.add.at(sell,(idx[mk],bins[mk]),quote[mk]);np.add.at(buy,(idx[~mk],bins[~mk]),quote[~mk])
    q=b[:,5];error=np.divide(abs(observed-q),q,out=np.full(n,np.nan),where=q>0)
    valid=(~missing)&(~bad)&np.isfinite(q)&(q>0)&(count>0)&(error<=tolerance)
    rows=[]
    for i in np.flatnonzero(valid):
        for j in range(levels if width[i]>0 else 1):
            if buy[i,j]+sell[i,j]>0:rows.append(dict(close_ms=int(t[i]),price=float(lows[i]+(j+.5)*width[i]),buy_quote=float(buy[i,j]),sell_quote=float(sell[i,j])))
    bq=buy.sum(axis=1);sq=sell.sum(axis=1)
    cov=pd.DataFrame(dict(close_ms=t,expected_quote=q,observed_quote=observed,relative_error=error,agg_records=count,status=np.where(missing,'MISSING_ARCHIVE',np.where(valid,'RECONCILED_1PCT','NOT_RECONCILED'))),index=np.arange(n))
    cov['buy_quote']=np.where(valid,bq,np.nan);cov['sell_quote']=np.where(valid,sq,np.nan);cov['delta_quote']=np.where(valid,bq-sq,np.nan)
    cov['delta_pct']=np.divide(100*(bq-sq),bq+sq,out=np.full(n,np.nan),where=valid&(bq+sq>0))
    return pd.DataFrame(rows,columns=['close_ms','price','buy_quote','sell_quote']),cov,dict(checked_days=covered,missing_days=unavailable)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--symbol',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--max-mib',type=int,default=1024);a=p.parse_args();download(a.root,a.symbol,a.start,a.end,a.max_mib)
if __name__=='__main__':main()

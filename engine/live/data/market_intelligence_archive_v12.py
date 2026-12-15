"""Public Binance USD-M 5m / 1d archive fetcher. No credentials, no orders.
Only writes under --cache and --out; download dates are explicit UTC [start,end).
"""
import argparse,calendar,concurrent.futures,hashlib,io,json,re,time,urllib.request,urllib.error,urllib.parse,zipfile
from datetime import date,timedelta
from pathlib import Path
import pandas as pd
import numpy as np

BASE='https://data.binance.vision/data/futures/um'
STEP=300000
COLS=['open_ms','open','high','low','close','volume','close_time','quote_volume','trades','taker_base','taker_quote','ignore']

def periods(start,end):
    d=start
    while d<end:
        nxt=(d.replace(day=28)+timedelta(days=4)).replace(day=1)
        if d.day==1 and nxt<=end:
            yield 'monthly',d.strftime('%Y-%m'),d,nxt;d=nxt
        else:
            yield 'daily',d.isoformat(),d,d+timedelta(days=1);d+=timedelta(days=1)

def get(url):
    for i in range(3):
        try:
            with urllib.request.urlopen(url,timeout=45) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:raise
            if i==2:raise
        except (OSError,TimeoutError):
            if i==2:raise
        time.sleep(2**i)

def atomic_write(path,data):
    tmp=path.with_name(path.name+'.tmp');tmp.write_bytes(data);tmp.replace(path)

def valid_symbol(symbol):
    # Binance lists Unicode tickers as well as ASCII ones. Keep the exact
    # exchange spelling; reject separators, controls, punctuation and traversal.
    return bool(symbol) and symbol == symbol.upper() and all(
        c.isalpha() or c in '0123456789' for c in symbol
    )

def archive_url(symbol,kind,key,interval):
    if not valid_symbol(symbol):
        raise ValueError(f'invalid symbol: {symbol!r}')
    filename=f'{symbol}-{interval}-{key}.zip'
    return f'{BASE}/{kind}/klines/{urllib.parse.quote(symbol,safe="")}/{interval}/{urllib.parse.quote(filename,safe="")}'

def verified_archive(symbol,kind,key,cache,interval):
    url=archive_url(symbol,kind,key,interval)
    filename=f'{symbol}-{interval}-{key}.zip';path=cache/symbol/filename;checksum=path.with_suffix('.zip.CHECKSUM');path.parent.mkdir(parents=True,exist_ok=True)
    raw=checksum.read_bytes() if checksum.exists() else get(url+'.CHECKSUM')
    sha=raw.decode().split()[0].lower()
    if not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError('invalid official checksum')
    data=path.read_bytes() if path.exists() else b''
    if hashlib.sha256(data).hexdigest()!=sha:data=get(url)
    if hashlib.sha256(data).hexdigest()!=sha:raise ValueError('SHA256 mismatch')
    if not path.exists() or path.read_bytes()!=data:atomic_write(path,data)
    if not checksum.exists():atomic_write(checksum,raw)
    return data,sha

def parse(data,interval):
    STEP={'5m':300000,'1d':86400000}[interval]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names=[n for n in z.namelist() if n.endswith('.csv')]
        if len(names)!=1:raise ValueError('unexpected archive contents')
        with z.open(names[0]) as f:d=pd.read_csv(f,header=None,names=COLS,dtype=str)
    if len(d) and str(d.open_ms.iloc[0]).lower() in ('open_time','open_timestamp','timestamp'):d=d.iloc[1:].copy()
    for c in COLS[:8]:d[c]=pd.to_numeric(d[c],errors='raise')
    if (d.open_ms%STEP!=0).any() or (d.close_time!=d.open_ms+STEP-1).any():raise ValueError('invalid archive time convention')
    d['close_ms']=d.open_ms.astype('int64')+STEP
    return d[['close_ms','open','high','low','close','volume','quote_volume']]

def fetch_symbol(symbol,start,end,cache,out,interval):
    frames=[];files=[];errors=[]
    def fetch(kind,key,lo,hi):
        try:
            data,sha=verified_archive(symbol,kind,key,cache,interval);d=parse(data,interval)
            t0=int(pd.Timestamp(lo,tz='UTC').timestamp()*1000);t1=int(pd.Timestamp(hi,tz='UTC').timestamp()*1000)
            if ((d.close_ms<=t0)|(d.close_ms>t1)).any():raise ValueError('archive outside requested period')
            frames.append(d);files.append({'period':key,'sha256':sha,'rows':len(d)})
        except urllib.error.HTTPError as e:
            if kind=='monthly' and e.code==404:
                day=lo
                while day<hi:fetch('daily',day.isoformat(),day,day+timedelta(days=1));day+=timedelta(days=1)
            else:errors.append({'period':key,'error':str(e)})
        except Exception as e:errors.append({'period':key,'error':str(e)})
    for args in periods(start,end):fetch(*args)
    n=0
    if frames:
        d=pd.concat(frames,ignore_index=True).sort_values('close_ms')
        if d.close_ms.duplicated().any():errors.append({'error':'duplicate timestamps; output not replaced'})
        else:
            tmp=out/f'{symbol}.csv.gz.tmp';d.to_csv(tmp,index=False,compression='gzip');tmp.replace(out/f'{symbol}.csv.gz');n=len(d)
    return {'symbol':symbol,'rows':n,'files':files,'errors':errors}

def main():
    p=argparse.ArgumentParser();p.add_argument('--interval',choices=['5m','1d'],required=True);p.add_argument('--universe',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--cache',required=True);p.add_argument('--out',required=True);p.add_argument('--workers',type=int,default=3);p.add_argument('--limit',type=int);a=p.parse_args();start=date.fromisoformat(a.start);end=date.fromisoformat(a.end)
    if start>=end or not 1<=a.workers<=6:raise ValueError('invalid interval/workers')
    symbols=sorted(set(Path(a.universe).read_text(encoding='utf-8-sig').split()));symbols=['BTCUSDT']+[s for s in symbols if s!='BTCUSDT']
    invalid=[s for s in symbols if not valid_symbol(s)]
    if invalid:raise ValueError(f'invalid symbols: {invalid!r}')
    if a.limit is not None:symbols=symbols[:a.limit]
    cache=Path(a.cache);out=Path(a.out);out.mkdir(parents=True,exist_ok=True);results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        fs=[pool.submit(fetch_symbol,s,start,end,cache,out,a.interval) for s in symbols]
        for f in concurrent.futures.as_completed(fs):
            x=f.result();results.append(x);print(x['symbol'],x['rows'],'rows',len(x['errors']),'errors',flush=True)
            tmp=out/'download_manifest.json.tmp';tmp.write_text(json.dumps({'interval':a.interval,'start':a.start,'end_exclusive':a.end,'symbols':sorted(results,key=lambda x:x['symbol'])},indent=2));tmp.replace(out/'download_manifest.json')
    print('ARCHIVE_FINISHED',len(results),'symbols; inspect manifest and coverage before research')
if __name__=='__main__':main()

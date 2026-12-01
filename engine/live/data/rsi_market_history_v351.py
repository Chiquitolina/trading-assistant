"""Offline Binance USD-M 1m dataset builder, V3.5.1-A. No live services or orders."""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import numpy as np
from engine.live.data.rsi_market_core import wilder

STEP = 60_000
DAY = 1440 * STEP
WARMUP = 400  # consecutive bars including current; SMA initialization is causal
FIELDS = ('open', 'high', 'low', 'close', 'volume', 'quote_volume', 'rsi_6')
SOURCE = 'BINANCE_USDM_TRADE_KLINES_1M'
ARCHIVE = 'https://data.binance.vision/data/futures/um'
REST = 'https://fapi.binance.com/fapi/v1/klines'
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SYMBOLS = ROOT / 'refs/v2_oct_20261011/oct_dashboard_symbols_290.txt'


def date_ms(s):
    return int(dt.datetime.strptime(s, '%Y-%m-%d').replace(tzinfo=dt.timezone.utc).timestamp()*1000)


def date_str(ms):
    return dt.datetime.fromtimestamp(ms/1000, dt.timezone.utc).strftime('%Y-%m-%d')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def atomic_json(path, value):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False), encoding='utf-8')
    os.replace(tmp, path)


def symbols_from(path):
    syms = [s.strip().upper() for s in Path(path).read_text(encoding='utf-8-sig').splitlines() if s.strip()]
    return valid_symbols(syms)


def valid_symbols(syms):
    if not syms or len(syms)>400 or len(set(syms))!=len(syms) or any(not (s.endswith('USDT') and 1<=len(s[:-4])<=30 and all(c.isalnum() for c in s[:-4]) and s==s.upper()) for s in syms):
        raise ValueError('Lista de símbolos USDT inválida o duplicada')
    return sorted(syms)


def make_plan(start, end, symbols):
    a,b=date_ms(start),date_ms(end)
    if not 0<b-a<=60*DAY or b>int(time.time()*1000)//DAY*DAY:
        raise ValueError('Elegir 1–60 días UTC completos, fin exclusivo no futuro')
    syms=valid_symbols(symbols)
    return dict(version='3.5.1-A', source=SOURCE, start=start,end_exclusive=end,start_ms=a,end_ms=b,
                origin_ms=a-DAY,warmup_bars=WARMUP,period=6,fields=list(FIELDS),symbols=syms,
                minutes=(b-a)//STEP, universe_sha256=sha(('\n'.join(syms)+'\n').encode()))


def missing_runs(mask):
    idx=np.flatnonzero(np.diff(np.r_[False,mask,False]))
    return [(int(a),int(b)) for a,b in zip(idx[::2],idx[1::2])]


def parse_row(row):
    if len(row)<8: raise ValueError('Kline corta')
    ts=int(row[0]); close_ts=int(row[6]); vals=tuple(float(row[i]) for i in (1,2,3,4,5,7))
    o,h,l,c,v,q=vals
    if ts%STEP or close_ts!=ts+STEP-1 or not all(math.isfinite(x) for x in vals) or min(o,h,l,c)<=0 or v<0 or q<0 or h<max(o,c) or l>min(o,c) or h<l:
        raise ValueError(f'Kline inválida: {ts}')
    return ts,vals


def insert_rows(grid, rows, origin, lo, hi):
    count=0
    for row in rows:
        if not row: continue
        if row[0] in ('open_time','openTime','Open time','Open Time'): continue
        ts,vals=parse_row(row)
        if not lo<=ts<hi: continue
        i=(ts-origin)//STEP
        if i<0 or i>=len(grid): raise ValueError('timestamp fuera de grilla')
        if np.isfinite(grid[i,3]):
            if not np.array_equal(grid[i,:6],vals): raise ValueError(f'Conflicto OHLCV {ts}')
        else:
            grid[i,:6]=vals; count+=1
    return count


def reconstruct(grid):
    grid[:,6]=np.nan
    for a,b in missing_runs(np.isfinite(grid[:,3])):
        if b-a<WARMUP: continue
        r=wilder(grid[a:b,3].tolist(),6)
        grid[a+WARMUP-1:b,6]=r[WARMUP-1:]
    return grid


class RemoteBlocked(RuntimeError): pass


class Client:
    def __init__(self, rest=False):
        self.rest=rest; self.last_rest=0.
    def get(self,url,missing=False):
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'RSI-history-v351/1.0'}),timeout=40) as resp:
                    data=resp.read(32*1024*1024+1)
                    if len(data)>32*1024*1024: raise ValueError('Respuesta excede 32 MiB')
                    return data
            except urllib.error.HTTPError as e:
                if e.code==404 and missing: return None
                if e.code in (401,403,418,429,451): raise RemoteBlocked(f'HTTP {e.code}; detener, no evadir límites/restricciones') from e
                if e.code<500 or attempt==3: raise
            except (urllib.error.URLError,TimeoutError):
                if attempt==3: raise
            time.sleep(2**attempt)
    def archive(self,symbol,kind,label):
        name=f'{symbol}-1m-{label}.zip'
        url=f'{ARCHIVE}/{kind}/klines/{urllib.parse.quote(symbol,safe="")}/1m/{urllib.parse.quote(name,safe="")}'
        check=self.get(url+'.CHECKSUM',missing=True)
        if check is None: return None
        # The digest is ASCII; Binance may append a UTF-8 filename.
        tokens=check.split(None,1)
        if not tokens or not re.fullmatch(rb'[0-9a-fA-F]{64}',tokens[0]):
            raise ValueError('CHECKSUM inválido')
        digest=tokens[0].decode('ascii').lower()
        raw=self.get(url)
        if sha(raw)!=digest: raise ValueError(f'SHA256 remoto no coincide: {url}')
        return raw,dict(source='ARCHIVE_SHA256',url=url,sha256=digest)
    def klines(self,symbol,a,b):
        if not self.rest: raise RuntimeError('REST no habilitado')
        # 500 candles per request, serialized, deliberately conservative.
        time.sleep(max(0,0.6-(time.monotonic()-self.last_rest)))
        self.last_rest=time.monotonic()
        url=REST+'?'+urllib.parse.urlencode(dict(symbol=symbol,interval='1m',startTime=a,endTime=b-1,limit=500))
        try: raw=self.get(url)
        except urllib.error.HTTPError as e:
            if e.code==400:
                # -1121 = invalid symbol; other errors still halt.
                body=e.read()
                try: invalid=json.loads(body).get('code')==-1121
                except (ValueError,AttributeError): invalid=False
                if invalid: return [],dict(source='REST_INVALID_SYMBOL',url=url,sha256=sha(body))
                raise ValueError(f'REST HTTP 400 {symbol} {date_str(a)}') from e
            raise
        rows=json.loads(raw)
        if not isinstance(rows,list): raise ValueError('Respuesta REST no es lista')
        return rows,dict(source='REST_TLS',url=url,sha256=sha(raw))


def zip_rows(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        members=[m for m in z.infolist() if not m.is_dir()]
        if len(members)!=1 or not members[0].filename.endswith('.csv') or members[0].file_size>64*1024*1024:
            raise ValueError('ZIP de klines inesperado')
        with z.open(members[0]) as f:
            yield from csv.reader(io.TextIOWrapper(f,encoding='utf-8-sig'))


def build_symbol(plan,symbol,client):
    origin,end=plan['origin_ms'],plan['end_ms']
    grid=np.full(((end-origin)//STEP,len(FIELDS)),np.nan,dtype=np.float64)
    provenance=[]; absent=[]
    months=sorted({date_str(t)[:7] for t in range(origin,end,DAY)})
    for month in months:
        result=client.archive(symbol,'monthly',month)
        if result:
            raw,meta=result; meta['inserted']=insert_rows(grid,zip_rows(raw),origin,origin,end); provenance.append(meta)
        else: absent.append('monthly:'+month)
    for t in range(origin,end,DAY):
        i=(t-origin)//STEP
        if np.isfinite(grid[i:i+1440,3]).all(): continue
        result=client.archive(symbol,'daily',date_str(t))
        if result:
            raw,meta=result; meta['inserted']=insert_rows(grid,zip_rows(raw),origin,t,t+DAY); provenance.append(meta)
        else: absent.append('daily:'+date_str(t))
    if client.rest:
        for a,b in missing_runs(~np.isfinite(grid[:,3])):
            for i in range(a,b,500):
                lo,hi=origin+i*STEP,origin+min(i+500,b)*STEP
                rows,meta=client.klines(symbol,lo,hi)
                meta['inserted']=insert_rows(grid,rows,origin,lo,hi); provenance.append(meta)
                if meta['source']=='REST_INVALID_SYMBOL':
                    reconstruct(grid); return grid,provenance,absent
    reconstruct(grid)
    return grid,provenance,absent


def stats(plan,grid):
    i=(plan['start_ms']-plan['origin_ms'])//STEP
    x=grid[i:]; valid=np.isfinite(x[:,3]); rsi=np.isfinite(x[:,6]); runs=missing_runs(~valid)
    return dict(expected=len(x),bars=int(valid.sum()),rsi_valid=int(rsi.sum()),missing=int((~valid).sum()),
                warmup_missing=int((~np.isfinite(grid[:i,3])).sum()),gap_runs=len(runs),
                max_gap=max((b-a for a,b in runs),default=0),
                missing_intervals=[dict(start=date_str(plan['start_ms']+a*STEP),start_open_ms=plan['start_ms']+a*STEP,end_open_exclusive_ms=plan['start_ms']+b*STEP,minutes=b-a) for a,b in runs],
                status='COMPLETE' if valid.all() and rsi.all() else 'PARTIAL')


def save_symbol(out,plan,symbol,grid,provenance,absent):
    path=out/(symbol+'.npz'); tmp=out/(symbol+'.npz.tmp')
    with tmp.open('wb') as f: np.savez_compressed(f,values=grid,origin_ms=np.int64(plan['origin_ms']))
    digest=file_sha(tmp); os.replace(tmp,path)
    meta=dict(symbol=symbol,sha256=digest,bytes=path.stat().st_size,provenance=provenance,archive_missing=absent,**stats(plan,grid))
    atomic_json(out/(symbol+'.json'),meta)
    return meta


def load_symbol(out,plan,symbol):
    path=out/(symbol+'.npz'); meta=json.loads((out/(symbol+'.json')).read_text())
    if meta['symbol']!=symbol or meta['sha256']!=file_sha(path): raise ValueError(f'Hash/identidad inválida: {symbol}')
    with np.load(path,allow_pickle=False) as data:
        grid=data['values']; origin=int(data['origin_ms'])
    if origin!=plan['origin_ms'] or grid.shape!=((plan['end_ms']-origin)//STEP,len(FIELDS)) or grid.dtype!=np.float64: raise ValueError('Forma de dataset inválida')
    return grid,meta


def prepare(out,plan):
    out.mkdir(parents=True,exist_ok=True); path=out/'plan.json'
    if path.exists():
        if json.loads(path.read_text())!=plan: raise ValueError('Plan congelado distinto; usar otro directorio')
    else: atomic_json(path,plan)


def audit(out,plan):
    rows=[]
    for s in plan['symbols']:
        try:
            grid,meta=load_symbol(out,plan,s)
            row={'symbol':s,**stats(plan,grid)}
            # recompute stats, not trust metadata counts
            for k in ('expected','bars','rsi_valid','missing','status'):
                if row[k]!=meta[k]: raise ValueError('Metadatos no coinciden')
        except FileNotFoundError: row=dict(symbol=s,status='NOT_BUILT',expected=plan['minutes'],bars=0,rsi_valid=0,missing=plan['minutes'])
        except (ValueError,KeyError,OSError) as e: row=dict(symbol=s,status='CORRUPT',expected=plan['minutes'],bars=0,rsi_valid=0,missing=plan['minutes'],error=str(e))
        rows.append(row)
    total=sum(r['expected'] for r in rows); bars=sum(r['bars'] for r in rows); rsi=sum(r['rsi_valid'] for r in rows)
    result=dict(source=SOURCE,expected=total,bars=bars,rsi_valid=rsi,coverage_pct=100*bars/total,rsi_coverage_pct=100*rsi/total,
                complete=sum(r['status']=='COMPLETE' for r in rows),partial=sum(r['status']=='PARTIAL' for r in rows),not_built=sum(r['status']=='NOT_BUILT' for r in rows),corrupt=sum(r['status']=='CORRUPT' for r in rows),symbols=rows)
    atomic_json(out/'audit.json',result)
    fields=['symbol','status','expected','bars','rsi_valid','missing','warmup_missing','gap_runs','max_gap','error']
    with (out/'coverage.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    return result


def compare_archive(out,plan,archive):
    from engine.live.data.rsi_market_replay import open_archive,decode
    rows=[]; grids={}
    # Only retain the close and RSI of the actual archived overlap.
    with open_archive(archive) as c:
        first,last=c.execute("SELECT MIN(close_ms),MAX(close_ms) FROM snapshots WHERE tf='1m' AND close_ms>? AND close_ms<=?",(plan['start_ms'],plan['end_ms'])).fetchone()
    if first is None:
        atomic_json(out/'snapshot_comparison.json',[]); return dict(matched=0,price_mismatch=0,rsi_gt_001=0)
    offset=(first-STEP-plan['origin_ms'])//STEP
    stop=(last-STEP-plan['origin_ms'])//STEP+1
    for s in plan['symbols']:
        try: grids[s]=load_symbol(out,plan,s)[0][offset:stop][:,[3,6]].copy()
        except FileNotFoundError: continue
    agg={s:dict(symbol=s,matched=0,price_mismatch=0,rsi_abs_sum=0.,rsi_abs_max=0.,rsi_gt_001=0) for s in grids}
    with open_archive(archive) as c:
        for ts,blob in c.execute("SELECT close_ms,payload FROM snapshots WHERE tf='1m' AND close_ms>? AND close_ms<=? ORDER BY close_ms",(plan['start_ms'],plan['end_ms'])):
            i=(ts-STEP-plan['origin_ms'])//STEP-offset
            if i<0 or i>=stop-offset: continue
            for row in decode('1m',ts,blob)['rows']:
                s=row['symbol']; p=row.get('price');r=row.get('rsi_6')
                if s not in grids or not isinstance(p,(int,float)) or not isinstance(r,(int,float)) or not math.isfinite(p) or not math.isfinite(r): continue
                x=grids[s][i];
                if not np.isfinite(x[1]): continue
                a=agg[s];d=abs(float(x[1])-r);a['matched']+=1;a['price_mismatch']+=int(not math.isclose(float(x[0]),p,rel_tol=1e-10,abs_tol=0));a['rsi_abs_sum']+=d;a['rsi_abs_max']=max(a['rsi_abs_max'],d);a['rsi_gt_001']+=int(d>.01)
    for a in agg.values():
        a['rsi_abs_mean']=a.pop('rsi_abs_sum')/a['matched'] if a['matched'] else None
        rows.append(a)
    atomic_json(out/'snapshot_comparison.json',rows)
    return dict(matched=sum(a['matched'] for a in rows),price_mismatch=sum(a['price_mismatch'] for a in rows),rsi_gt_001=sum(a['rsi_gt_001'] for a in rows))


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='cmd',required=True)
    for cmd in ('plan','fetch'):
        q=sub.add_parser(cmd);q.add_argument('--start',required=True);q.add_argument('--end',required=True,help='UTC exclusive');q.add_argument('--out',required=True,type=Path);q.add_argument('--symbols-file',type=Path,default=DEFAULT_SYMBOLS);q.add_argument('--symbols',nargs='+');
        if cmd=='fetch': q.add_argument('--rest',action='store_true');q.add_argument('--retry-partial',action='store_true');q.add_argument('--min-free-gib',type=float,default=5.);q.add_argument('--max-new-symbols',type=int,default=400)
    q=sub.add_parser('audit');q.add_argument('--out',required=True,type=Path)
    q=sub.add_parser('compare');q.add_argument('--out',required=True,type=Path);q.add_argument('--archive',required=True,type=Path)
    args=p.parse_args(argv);out=args.out.resolve()
    if args.cmd in ('audit','compare'):
        plan=json.loads((out/'plan.json').read_text())
        if args.cmd=='compare': print(json.dumps(compare_archive(out,plan,args.archive)));return
    else:
        plan=make_plan(args.start,args.end,args.symbols or symbols_from(args.symbols_file))
        if args.cmd=='plan':
            print(json.dumps(dict(**plan,expected_rows=plan['minutes']*len(plan['symbols']),raw_array_mib=round((plan['minutes']+1440)*len(plan['symbols'])*len(FIELDS)*8/2**20,1)),indent=2));return
        if args.min_free_gib<1 or args.max_new_symbols<1: p.error('min-free >=1 GiB y max-new-symbols >=1')
        prepare(out,plan); lock=out/'.fetch.lock'
        try: fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
        except FileExistsError: raise RuntimeError('Otro fetch activo o lock residual; comprobar antes de retirar')
        client=Client(args.rest); count=0
        try:
            for s in plan['symbols']:
                if count>=args.max_new_symbols: break
                try:
                    _,old=load_symbol(out,plan,s)
                    if old['status']=='COMPLETE' or not args.retry_partial: continue
                except FileNotFoundError: pass
                if shutil.disk_usage(out).free<args.min_free_gib*2**30: raise RuntimeError('Espacio libre insuficiente; no continuar')
                grid,prov,absent=build_symbol(plan,s,client)
                m=save_symbol(out,plan,s,grid,prov,absent);count+=1
                print(f"{s}: {m['status']} bars={m['bars']}/{m['expected']} RSI={m['rsi_valid']} gaps={m['gap_runs']}",flush=True)
        finally: lock.unlink(missing_ok=True)
    result=audit(out,plan); print(json.dumps({k:v for k,v in result.items() if k!='symbols'},indent=2))


if __name__=='__main__': main()

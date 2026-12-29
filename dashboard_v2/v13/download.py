"""Offline pipeline, resumable, official archives only."""
import shutil
import argparse, concurrent.futures as cf, hashlib, io, json, pathlib, sys, time, urllib.request, urllib.parse, urllib.error, xml.etree.ElementTree as ET
import pandas as pd
import numpy as np
ROOT=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'source_v1'))
from download import load, audit
BASE='https://data.binance.vision/data/futures/um/monthly/klines'
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
MONTHS=['2026-09','2026-10','2026-11']
def get(url,attempts=3):
 for i in range(attempts):
  try:
   with urllib.request.urlopen(url,timeout=35) as r:return r.read()
  except urllib.error.HTTPError as e:
   if e.code==404:raise
   if i==attempts-1:raise
  except Exception:
   if i==attempts-1:raise
  time.sleep(0.5*2**i)
def candidates():
 j=json.loads((ROOT.parent/'reference/universe.json').read_text())
 e=json.loads((ROOT.parent/'reference/exchange_info.json').read_text())
 types={x['symbol']:x.get('underlyingType','unknown') for x in e['symbols']}
 allsyms=sorted(set(j['archive'])|set(j['active']))
 primary=[s for s in allsyms if types.get(s)=='COIN' and s!='BTCUSDT']
 pilot=['BTCUSDT']+sorted(primary,key=lambda s:hashlib.sha256(('MBP13:'+s).encode()).hexdigest())[:19]
 return allsyms,types,pilot
def atomjson(p,d):
 p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(d,indent=2));tmp.replace(p)
def task(s,typ,root):
 out=root/'audit'/(s+'.json')
 if out.exists():
  old=json.loads(out.read_text())
  if all(r['status'] in ('verified','absent') and (r['status']!='verified' or ((path:=root/'raw'/('symbol='+s)/('month='+r['month'])/'data.parquet').exists() and hashlib.sha256(path.read_bytes()).hexdigest()==r.get('parquet_sha256'))) for r in old):return old
 pref=f'data/futures/um/monthly/klines/{s}/1m/{s}-1m-2026-'
 try:
  r=ET.fromstring(get(S3+'?'+urllib.parse.urlencode({'list-type':'2','prefix':pref,'max-keys':1000})))
  if r.findtext('{*}IsTruncated')=='true':raise RuntimeError('unexpected truncated listing')
  keys={k.text for k in r.findall('.//{*}Contents/{*}Key')}
 except Exception as e:
  rows=[dict(symbol=s,type=typ,month=m,status='inventory_error',error=repr(e)) for m in MONTHS];atomjson(out,rows);return rows
 rows=[]
 for month in MONTHS:
  name=f'{s}-1m-{month}.zip';key=f'data/futures/um/monthly/klines/{s}/1m/{name}'
  rec=dict(symbol=s,type=typ,month=month,url=f'{BASE}/{urllib.parse.quote(s,safe=str())}/1m/{urllib.parse.quote(name,safe=str())}')
  path=root/'raw'/('symbol='+s)/('month='+month)/'data.parquet'
  if key not in keys:rec['status']='absent'
  else:
   try:
    if shutil.disk_usage(root).free<350_000_000:raise RuntimeError('insufficient disk space')
    b=get(rec['url']); sha=get(rec['url']+'.CHECKSUM').decode().split()[0]
    assert hashlib.sha256(b).hexdigest()==sha,'checksum mismatch'
    d=load(b);rec.update(audit(d,month))
    d=d[d.time>=int(pd.Timestamp('2026-09-02',tz='UTC').timestamp()*1000)]
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');d.to_parquet(tmp,index=False,compression='zstd');tmp.replace(path)
    rec.update(status='verified',sha256=sha,bytes=len(b),retained_rows=len(d),parquet_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
   except Exception as e:rec.update(status='download_error',error=repr(e))
  rows.append(rec)
 atomjson(out,rows);return rows
def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=pathlib.Path,required=True);p.add_argument('--workers',type=int,default=20);p.add_argument('--pilot-only',action='store_true');p.add_argument('--skip-pilot',action='store_true');p.add_argument('--reverse',action='store_true');p.add_argument('--only-errors',action='store_true');a=p.parse_args()
 syms,types,pilot=candidates();a.root.mkdir(parents=True,exist_ok=True)
 atomjson(a.root/'universe.json',dict(candidates=syms,pilot=pilot,types=types))
 rest=sorted(set(syms)-set(pilot),key=lambda s:hashlib.sha256(('MBP13:'+s).encode()).hexdigest())
 order=pilot if a.pilot_only else rest if a.skip_pilot else pilot+rest
 if a.only_errors:
  order=[s for s in order if not (a.root/'audit'/(s+'.json')).exists() or any(r['status'] not in ('verified','absent') for r in json.loads((a.root/'audit'/(s+'.json')).read_text()))]
 if a.reverse:order.reverse()
 with cf.ThreadPoolExecutor(a.workers) as ex:
  fs={ex.submit(task,s,types.get(s,'unknown'),a.root):s for s in order}
  for i,f in enumerate(cf.as_completed(fs),1):
   try:r=f.result();print(i,len(order),fs[f],','.join(x['status'] for x in r),flush=True)
   except Exception as e:print(i,fs[f],repr(e),flush=True)
if __name__=='__main__':main()

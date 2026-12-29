"""Enumerate available monthly ZIPs for all archived candidate symbols.
This is availability only, not checksum verification.
"""
import argparse,concurrent.futures as cf,json,urllib.parse,xml.etree.ElementTree as ET
from pathlib import Path
import pandas as pd
from .download import S3,MONTHS,get,candidates
def one(s,typ):
 pref=f'data/futures/um/monthly/klines/{s}/1m/{s}-1m-2026-'
 try:
    x=ET.fromstring(get(S3+'?'+urllib.parse.urlencode({'list-type':'2','prefix':pref,'max-keys':1000})))
    if x.findtext('{*}IsTruncated')=='true':raise RuntimeError('truncated')
    keys={k.text for k in x.findall('.//{*}Contents/{*}Key')}
    return [dict(symbol=s,type=typ,month=m,availability='listed' if pref+m[5:]+'.zip' in keys else 'absent') for m in MONTHS]
 except Exception as e:return [dict(symbol=s,type=typ,month=m,availability='inventory_error',error=repr(e)) for m in MONTHS]
def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--workers',type=int,default=32);a=p.parse_args()
 syms,types,pilot=candidates();rows=[];known=set()
 for f in (a.root/'audit').glob('*.json'):
    z=json.loads(f.read_text())
    if all(r['status'] in ('verified','absent','download_error') for r in z):
      known.add(z[0]['symbol']);rows.extend(dict(symbol=r['symbol'],type=r['type'],month=r['month'],availability='absent' if r['status']=='absent' else 'listed') for r in z)
 with cf.ThreadPoolExecutor(a.workers) as pool:
    fs={pool.submit(one,s,types.get(s,'unknown')):s for s in syms if s not in known}
    for i,f in enumerate(cf.as_completed(fs),1):
      rows.extend(f.result())
      if i%25==0:
       print(i,len(fs),flush=True);pd.DataFrame(rows).sort_values(['symbol','month']).to_csv(a.out,index=False)
 pd.DataFrame(rows).sort_values(['symbol','month']).to_csv(a.out,index=False)
 print(pd.DataFrame(rows).availability.value_counts(),flush=True)
if __name__=='__main__':main()

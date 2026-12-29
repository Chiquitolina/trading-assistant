import hashlib, urllib.request as u, urllib.error, xml.etree.ElementTree as E, json, pathlib as P, concurrent.futures as F, zipfile, io, pandas as pd, numpy as np, argparse, time
ROOT=P.Path(__file__).resolve().parent
BASE='https://data.binance.vision/data/futures/um/monthly/klines'
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
def get(url):
 for i in range(2):
  try:
   with u.urlopen(url,timeout=30) as r:return r.read()
  except urllib.error.HTTPError as e:
   if e.code in (404,403):raise
  except Exception:
   if i:raise
 raise RuntimeError(url)
def universe():
 from urllib.parse import urlencode
 active=json.loads(get('https://fapi.binance.com/fapi/v1/exchangeInfo'))
 (ROOT/'results/exchange_info.json').write_text(json.dumps(active))
 active={x['symbol'] for x in active['symbols'] if x['status']=='TRADING' and x['quoteAsset']=='USDT' and x['contractType']=='PERPETUAL'}
 p=[]; token=None
 while True:
  q={'list-type':'2','prefix':'data/futures/um/monthly/klines/','delimiter':'/','max-keys':1000}
  if token:q['continuation-token']=token
  r=E.fromstring(get(S3+'?'+urlencode(q)))
  p.extend(x.text.split('/')[-2] for x in r.findall('.//{*}CommonPrefixes/{*}Prefix'))
  token=r.findtext('{*}NextContinuationToken')
  if not token:break
 arch={s for s in p if s.endswith('USDT')}
 key=lambda s:hashlib.sha256(('MBP1:'+s).encode()).hexdigest()
 sample={'BTCUSDT':'anchor'}|{s:'active_sample' for s in sorted(active-{'BTCUSDT'},key=key)[:63]}|{s:'archive_sample' for s in sorted(arch-active,key=key)[:32]}
 (ROOT/'results/universe.json').write_text(json.dumps({'active':sorted(active),'archive':sorted(arch),'sample':sample},indent=2))
 return sample
COLS=['time','open','high','low','close','volume','close_time','quote','trades','taker_base','taker_quote','ignore']
def load(b):
 with zipfile.ZipFile(io.BytesIO(b)) as z:
  f=z.open(z.namelist()[0]); first=f.readline(); f.close()
  d=pd.read_csv(z.open(z.namelist()[0]),header=None,names=COLS,skiprows=int(not first.split(b',')[0].isdigit()))
 return d
def audit(d,month):
 start=pd.Timestamp(month+'-01',tz='UTC'); end=start+pd.offsets.MonthBegin(1)
 t=d.time.to_numpy(); a=d[['open','high','low','close','volume','quote','trades','taker_base','taker_quote']].to_numpy(float)
 o,h,l,c,v,q,n,tb,tq=a.T
 assert len(d)>0 and np.isfinite(a).all() and (t%60000==0).all() and (d.close_time==t+59999).all()
 assert (t>=int(start.timestamp()*1000)).all() and (t<int(end.timestamp()*1000)).all() and (np.diff(t)>0).all()
 assert (l>0).all() and ((h>=np.maximum(o,c))&(l<=np.minimum(o,c))).all()
 assert (a[:,4:]>=0).all() and (tb<=v+1e-7*np.maximum(v,1)).all() and (tq<=q+1e-7*np.maximum(q,1)).all()
 return {'rows':len(d),'gap_count':int((np.diff(t)!=60000).sum()),'zero_trade':int((n==0).sum()),'first':int(t[0]),'last':int(t[-1]),'expected':int((end-start).total_seconds()/60)}
def one(item,month):
 s,group=item; name=f'{s}-1m-{month}.zip'; url=f'{BASE}/{s}/1m/{name}'; rec={'symbol':s,'group':group,'month':month,'url':url}
 try:
  b=get(url); sha=get(url+'.CHECKSUM').decode().split()[0]; actual=hashlib.sha256(b).hexdigest(); assert sha==actual,'sha mismatch'
  d=load(b); rec.update(audit(d,month)); rec.update(status='verified',sha256=sha,bytes=len(b)); d.to_parquet(ROOT/'data'/f'{s}-{month}.parquet',index=False)
 except urllib.error.HTTPError as e:rec.update(status=f'HTTP_{e.code}',error=str(e))
 except Exception as e:rec.update(status='error',error=repr(e))
 return rec
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--month',default='2026-11');p.add_argument('--workers',type=int,default=16);p.add_argument('--all',action='store_true');a=p.parse_args()
 file=ROOT/'results/universe.json'; sample=universe() if not file.exists() else json.loads(file.read_text())['sample']
 if a.all:
  x=json.loads(file.read_text());sample={s:'archive' for s in set(x['archive'])|set(x['active'])}
 out=ROOT/f'results/coverage-{a.month}.csv'; rows=[]
 with F.ThreadPoolExecutor(a.workers) as ex:
  futures=[ex.submit(one,i,a.month) for i in sample.items()]
  for f in F.as_completed(futures):
   r=f.result();rows.append(r); print(r['symbol'],r['status'],r.get('rows',''),flush=True);pd.DataFrame(rows).sort_values('symbol').to_csv(out,index=False)

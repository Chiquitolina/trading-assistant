from .acquire import *
import sys, requests
def get(url):
    if not hasattr(local,'http'):local.http=requests.Session()
    for i in range(8):
        try:
            r=local.http.get(url,timeout=45)
            if r.status_code==404:return None
            r.raise_for_status()
            return r.content
        except Exception:
            if i==7:raise
            time.sleep(min(20,2**i))
def main(dest,workers):
    folder=Path(dest);folder.mkdir(exist_ok=True,parents=True)
    syms=json.loads((P/'universe.json').read_text())['full']
    hist=pd.read_csv(P.parent/'v13/full_results/coverage.csv').set_index(['symbol','month'])
    panel=pd.read_csv(P/'results/coverage.csv').set_index(['symbol','period'])
    jobs=[(s,p) for s in reversed(syms) for p in MONTHS+DAYS]
    def work(pair):
        s,p=pair
        file=folder/(s+'_'+p+'.zip')
        url=f"{BASE}/{'monthly' if len(p)==7 else 'daily'}/klines/{quote(s,safe='')}/1m/{quote(s,safe='')}-1m-{p}.zip"
        try:
            if file.exists():return 'cached'
            if file.with_suffix('.404').exists():return '404'
            b=get(url)
            if b is None:
                file.with_suffix('.404').touch()
                return '404'
            sha=hashlib.sha256(b).hexdigest()
            old=hist.loc[(s,p),'sha256'] if len(p)==7 and (s,p) in hist.index else None
            if (s,p) in panel.index:old=panel.loc[(s,p),'sha256']
            ck=old if isinstance(old,str) else get(url+'.CHECKSUM').decode().split()[0]
            if sha!=ck:raise ValueError('mismatch')
            file.with_suffix('.sha').write_text(sha)
            file.with_suffix('.tmp2').write_bytes(b)
            file.with_suffix('.tmp2').replace(file)
            return 'ok'
        except Exception as e:
            print(pair,repr(e),flush=True);return 'error'
    counts={}
    with cf.ThreadPoolExecutor(workers) as ex:
        for i,f in enumerate(cf.as_completed([ex.submit(work,x) for x in jobs]),1):
            k=f.result();counts[k]=counts.get(k,0)+1
            if i%100==0 or i==len(jobs):print(i,counts,time.time(),flush=True)
    if counts.get('error'):raise RuntimeError('Unresolved archives. Resume using the same destination.')
if __name__=='__main__':main(sys.argv[1],int(sys.argv[2]))

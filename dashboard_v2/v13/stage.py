"""Resumable per-symbol feature staging; never deletes verified raws by default."""
import argparse,concurrent.futures as cf,json,hashlib,time,shutil
from pathlib import Path
from .engine import load_symbol,causal_snapshots,build_symbol
def stage_symbol(root,scratch,s,kind):
    key=hashlib.sha256(s.encode()).hexdigest()[:24]
    marks=scratch/'marks';marks.mkdir(parents=True,exist_ok=True)
    marker=marks/(key+'.json')
    audit=root/'audit'/(s+'.json')
    records=json.loads(audit.read_text())
    if not all(r['status'] in ('verified','absent') for r in records):return False
    sig=hashlib.sha256(audit.read_bytes()).hexdigest()
    if marker.exists() and json.loads(marker.read_text()).get('audit_sha256')==sig:return True
    if shutil.disk_usage(scratch).free<200_000_000:raise RuntimeError('Insufficient staging space')
    for sub in ['snap','label']:(scratch/sub).mkdir(exist_ok=True)
    d=load_symbol(root,s)
    if any(r['status']=='verified' for r in records) and d.empty:raise RuntimeError('Verified raw missing')
    for sub,fn in [('snap',causal_snapshots),('label',build_symbol)]:
        p=scratch/sub/(key+'.parquet')
        a=fn(d,s,kind) if not d.empty else d
        if a.empty:
            if p.exists():p.unlink()
        else:
            tmp=p.with_suffix('.tmp');a.to_parquet(tmp,index=False,compression='zstd');tmp.replace(p)
    marker.write_text(json.dumps({'symbol':s,'audit_sha256':sig}))
    return True
def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--scratch',type=Path,required=True);p.add_argument('--workers',type=int,default=3);p.add_argument('--watch',action='store_true');a=p.parse_args()
 a.scratch.mkdir(parents=True,exist_ok=True);u=json.loads((a.root/'universe.json').read_text())
 seen=set()
 while True:
    files=[f for f in (a.root/'audit').glob('*.json') if f.stem not in seen]
    with cf.ThreadPoolExecutor(a.workers) as ex:
      fs={ex.submit(stage_symbol,a.root,a.scratch,f.stem,u['types'].get(f.stem,'unknown')):f.stem for f in files}
      for f in cf.as_completed(fs):
        s=fs[f]
        try:
          if f.result():seen.add(s)
        except Exception as e:print('stage error',s,repr(e),flush=True)
    print('staged',len(seen),'/',len(u['candidates']),flush=True)
    if not a.watch or len(seen)==len(u['candidates']) or shutil.disk_usage(a.scratch).free<250_000_000:break
    time.sleep(5)
if __name__=='__main__':main()

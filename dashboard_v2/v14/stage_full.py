"""Validate ZIP contents before computing snapshots. One independent process per task."""
from .validate import *
from .acquire import read_zip, BASE, quote
import concurrent.futures as cf
import sys,time
U=json.loads((P/'universe.json').read_text())
HIST=pd.read_csv(P.parent/'v13/full_results/coverage.csv').set_index(['symbol','month'])
PANEL=pd.read_csv(P/'results/coverage.csv').set_index(['symbol','period'])
def process(args):
    root,stage_dir,s=args
    data=[];records=[]
    for p in MONTHS+DAYS:
        path=root/(s+'_'+p+'.zip')
        url=f"{BASE}/{'monthly' if len(p)==7 else 'daily'}/klines/{quote(s,safe='')}/1m/{quote(s,safe='')}-1m-{p}.zip"
        r=dict(symbol=s,period=p,url=url,status='absent')
        if path.exists():
            b=path.read_bytes()
            sha=hashlib.sha256(b).hexdigest()
            if sha!=path.with_suffix('.sha').read_text():raise ValueError(path)
            x,meta=read_zip(b,p)
            data.append(x)
            r.update(meta,status='verified',sha256=sha)
        elif not path.with_suffix('.404').exists():raise FileNotFoundError(path)
        for ref in (HIST,PANEL):
            if (s,p) in ref.index:
                old=ref.loc[(s,p)]
                if old.status!=r['status'] or (old.status=='verified' and old.sha256!=r['sha256']):raise ValueError(('archive drift',s,p))
        records.append(r)
    d=pd.concat(data,ignore_index=True)
    if d.time.duplicated().any() or not d.time.is_monotonic_increasing:raise ValueError(s)
    d=d[d.time>=ms(START)]
    spans=d.groupby(d.time.diff().ne(60000).cumsum()).size()
    stats=dict(symbol=s,segments=len(spans),short_segments=int(((spans>=270)&(spans<316)).sum()),minutes=len(d),duplicates=0,dec_minutes=int((d.time>=ms(FWD)).sum()),zero_trade_dec=int(((d.time>=ms(FWD))&(d.trades==0)).sum()))
    old=e.START,e.SPLIT,e.END
    try:
        e.START,e.SPLIT,e.END=ms(START),ms(SPLIT),ms(END)
        sn=e.causal_snapshots(d,s,'COIN')
        e.END=ms(FWD)
        hist=e.build_symbol(d,s,'COIN')
        e.START,e.SPLIT,e.END=ms(FWD)-1,ms(FWD),ms(END)
        fw=e.build_symbol(d,s,'COIN')
        if not fw.empty:fw['split']='forward'
        labels=pd.concat([hist,fw],ignore_index=True)
    finally:e.START,e.SPLIT,e.END=old
    for c,a in [('snap',sn),('label',labels)]:
        if not a.empty:a.to_parquet(stage_dir/c/(s+'.parquet'),index=False,compression='zstd')
    for h in (15,60):stats['forward_'+str(h)]=int(((labels.split=='forward')&(labels.horizon==h)).sum())
    stats['forward_snapshots']=int(((sn.available_at>=ms(FWD))&(sn.available_at<ms(END))).sum())
    stats['reason']='eligible' if stats['forward_15'] else ('no December minutes' if not stats['dec_minutes'] else 'no valid 15m labels')
    tmp=stage_dir/'meta'/(s+'.tmp')
    tmp.write_text(json.dumps([stats,records]))
    tmp.replace(tmp.with_suffix('.json'))
    return s
def main(root,stage_dir,watch=False):
    for sub in ['snap','label','meta']:(stage_dir/sub).mkdir(exist_ok=True,parents=True)
    with cf.ProcessPoolExecutor(3) as pool:
        pending=set(U['full'])-{x.stem for x in (stage_dir/'meta').glob('*.json')}
        while pending:
            ready=[s for s in sorted(pending) if all((root/(s+'_'+p+'.zip')).exists() or (root/(s+'_'+p+'.404')).exists() for p in MONTHS+DAYS)]
            for s in pool.map(process,[(root,stage_dir,s) for s in ready]):
                pending.remove(s);print(s,len(pending),flush=True)
            if pending and not watch:raise RuntimeError(sorted(pending))
            if not ready:time.sleep(3)
if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]),'--watch' in sys.argv)

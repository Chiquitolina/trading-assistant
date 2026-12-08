"""Read-only HEAD inventory of public USD-M aggTrades. No trade bodies downloaded."""
import argparse, concurrent.futures, datetime as dt, json, urllib.request, urllib.error, urllib.parse
from pathlib import Path
from engine.live.data.quant_features_footprint_v13 import URL,paths

def sample_dates(start,end,n):
    lo,hi=dt.date.fromisoformat(start),dt.date.fromisoformat(end);total=(hi-lo).days+1
    if not 1<=total<=366 or not 1<=n<=total:raise ValueError('Invalid date range or sample size')
    # Equidistant dates, including endpoints; a single observation uses midpoint.
    indices=[(total-1)//2] if n==1 else [round(i*(total-1)/(n-1)) for i in range(n)]
    return total,[(lo+dt.timedelta(days=i)).isoformat() for i in indices]

def probe(item):
    symbol,day=item;p,_=paths('.',symbol,day)
    url=URL+'/'+urllib.parse.quote(symbol,safe='')+'/'+urllib.parse.quote(p.name,safe='')
    row=dict(symbol=symbol,day=day,status='ERROR',bytes=None)
    try:
        with urllib.request.urlopen(urllib.request.Request(url,method='HEAD'),timeout=20) as f:
            size=f.headers.get('Content-Length');row.update(status='AVAILABLE' if size is not None and int(size)>0 else 'UNKNOWN_SIZE',bytes=int(size) if size is not None and int(size)>0 else None)
    except urllib.error.HTTPError as exc:row.update(status='MISSING_404' if exc.code==404 else 'HTTP_ERROR',error=str(exc.code))
    except Exception as exc:row['error']=str(exc)
    return row

def summarize(rows,total,nsymbols,days):
    counts={k:sum(r['status']==k for r in rows) for k in sorted({r['status'] for r in rows})};size=sum(r['bytes'] or 0 for r in rows);unknown=sum(r['status'] not in ('AVAILABLE','MISSING_404') for r in rows)
    return dict(symbols=nsymbols,calendar_days=total,sample_days=days,planned_daily_archives=nsymbols*total,probed=len(rows),status_counts=counts,sampled_zip_bytes=size,estimated_zip_bytes=round(size*total/len(days)) if not unknown else None,estimate_note='Extrapolation of sampled days; 404 counted as absent, not guaranteed missing forever; not a capacity guarantee. No checksums or trade bodies fetched. Unknown responses suppress estimate.')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--sample-days',type=int,default=3);p.add_argument('--workers',type=int,default=4);p.add_argument('--output',required=True);a=p.parse_args()
    if not 1<=a.workers<=4:raise ValueError('Use 1–4 workers')
    out=Path(a.output)
    if out.exists():raise FileExistsError(out)
    s=json.loads((Path(a.run)/'summary.json').read_text());symbols=sorted(set(s['symbols']));total,days=sample_dates(a.start,a.end,a.sample_days)
    if not symbols:raise ValueError('No symbols')
    jobs=[(symbol,day) for symbol in symbols for day in days];rows=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for i,r in enumerate(pool.map(probe,jobs),1):
            rows.append(r)
            if i%50==0 or i==len(jobs):print(f'FOOTPRINT_INVENTORY {i}/{len(jobs)}',flush=True)
    summary=summarize(rows,total,len(symbols),days);out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as f:json.dump(dict(summary=summary,files=rows),f,indent=2,ensure_ascii=False)
    print(json.dumps(summary,indent=2))
if __name__=='__main__':main()

"""Offline extraction from V1.2.1 verified archive cache. No HTTP requests.
One TF at a time, streaming cross-section, no per-symbol history matrix.
"""
import argparse,hashlib,io,json,zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.market_intelligence_archive_v12 import COLS as ARCH_COLS,valid_symbol
from engine.live.data.market_intelligence_live_v11 import boundary
from engine.live.data.market_intelligence_v1 import TF,MIN
from engine.live.data.market_flow_v13 import COLS,aggregate,summarize,cvd
from engine.live.data.market_intelligence_live_v13 import universe

def read_archive(raw,minutes):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files=[n for n in z.namelist() if n.endswith('.csv')]
        if len(files)!=1:raise ValueError('unexpected zip contents')
        with z.open(files[0]) as f:d=pd.read_csv(f,header=None,names=ARCH_COLS,dtype=str)
    if len(d) and d.open_ms.iloc[0].lower() in ('open_time','open_timestamp','timestamp'):d=d.iloc[1:].copy()
    cols=['open_ms','close_time']+COLS
    d=d[cols].apply(pd.to_numeric,errors='raise');step=minutes*MIN
    a=d[COLS].to_numpy(float);o,h,l,p,q,b,n=a.T
    if not np.isfinite(d.to_numpy(float)).all() or (d.open_ms%step!=0).any() or (d.close_time!=d.open_ms+step-1).any() or (a[:,:4]<=0).any() or (h<np.maximum(o,p)).any() or (l>np.minimum(o,p)).any() or (h<l).any() or (q<0).any() or (b<0).any() or (b>q).any() or (n<0).any() or (n%1!=0).any():raise ValueError('invalid archive rows')
    d.index=pd.Index(d.open_ms.astype('int64')+step,name='close_ms');return d[COLS].sort_index()

def load_symbol(cache,record,interval):
    s=record['symbol'];minutes=5 if interval=='5m' else 1440;parts=[];errors=[]
    if not valid_symbol(s):raise ValueError('invalid manifest symbol')
    for f in record['files']:
        key=f['period'];
        try:
            # Period comes from manifest, validate before filesystem access.
            period=pd.Timestamp(key);expected=period.strftime('%Y-%m' if len(key)==7 else '%Y-%m-%d')
            if key!=expected:raise ValueError('invalid period')
            path=cache/s/f'{s}-{interval}-{key}.zip';raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest();official=path.with_suffix('.zip.CHECKSUM').read_text().split()[0].lower()
            if sha!=f['sha256'].lower() or sha!=official:raise ValueError('checksum mismatch')
            d=read_archive(raw,minutes)
            if len(d)!=f['rows']:raise ValueError('row count mismatch')
            lo=int(pd.Timestamp(key,tz='UTC').timestamp()*1000);hi=int((pd.Timestamp(key,tz='UTC')+(pd.offsets.MonthBegin(1) if len(key)==7 else pd.Timedelta(days=1))).timestamp()*1000)
            if ((d.index<=lo)|(d.index>hi)).any():raise ValueError('archive outside period')
            parts.append(d)
        except (OSError,ValueError,KeyError,zipfile.BadZipFile,IndexError) as e:errors.append({'period':key,'error':str(e)})
    if not parts:return pd.DataFrame(columns=COLS,index=pd.Index([],dtype='int64',name='close_ms')),errors
    d=pd.concat(parts).sort_index()
    if d.index.has_duplicates:raise ValueError('overlapping archive periods')
    return d,errors

def build(cache,man5,mand,uni,out,start,end,pilot=False):
    cache=Path(cache);out=Path(out);out.mkdir(parents=True,exist_ok=True);man={}
    for path,interval in [(man5,'5m'),(mand,'1d')]:
        m=json.loads(Path(path).read_text());records={r['symbol']:r for r in m['symbols']}
        if m['interval']!=interval or len(records)!=len(m['symbols']) or not set(uni)<=set(records):raise ValueError(f'{interval}: missing symbols or incomplete manifest')
        if pd.Timestamp(m['start'],tz='UTC').value//1000000>start or pd.Timestamp(m['end_exclusive'],tz='UTC').value//1000000<end:raise ValueError('manifest date coverage insufficient')
        man[interval]=records
    audit={};counts={}
    for tf,m in TF.items():
        interval='1d' if tf in ('1D','7D') else '5m';source=1440 if interval=='1d' else 5;step=m*MIN
        first=boundary(start,tf);first+=step if first<start else 0;grid=pd.Index(np.arange(first,end+1,step),name='close_ms');audit[tf]={}
        def parts():
            for s in uni:
                try:
                    rec=man[interval][s];d,err=load_symbol(cache,rec,interval);d=d.loc[(d.index>first-step)&(d.index<=end)];b=aggregate(d,tf,source);audit[tf][s]={'bars':len(b),'cache_errors':err,'archive_errors':rec.get('errors',[])};yield s,b
                except (OSError,ValueError,KeyError) as e:audit[tf][s]={'error':str(e)}
        a=summarize(parts(),uni,grid);v=cvd(((int(t),r) for t,r in a[['delta_quote','cohort']].iterrows()),step);a['cvd_quote']=[x[0] for x in v];a['cvd_segment_ms']=[x[1] for x in v]
        tmp=out/f'{tf}.csv.gz.tmp';a.to_csv(tmp,compression='gzip');tmp.replace(out/f'{tf}.csv.gz');counts[tf]=int((a.coverage_pct>=95).sum());print('FLOW_HISTORY_V13',tf,len(a),'rows',counts[tf],'valid coverage',flush=True)
    meta=dict(schema='market_flow_history_v13',universe=uni,pilot=pilot,start_ms=start,end_ms=end,provenance='verified cached archives, reconstructed closed candles, fixed current universe',valid_rows=counts,audit=audit);tmp=out/'manifest.json.tmp';tmp.write_text(json.dumps(meta,ensure_ascii=False,indent=2));tmp.replace(out/'manifest.json');return meta

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',required=True);p.add_argument('--manifest-5m',required=True);p.add_argument('--manifest-1d',required=True);p.add_argument('--universe',required=True);p.add_argument('--out',required=True);p.add_argument('--start',default='2026-09-01');p.add_argument('--end',default='2026-12-12');p.add_argument('--limit',type=int);a=p.parse_args();start=int(pd.Timestamp(a.start,tz='UTC').timestamp()*1000);end=int(pd.Timestamp(a.end,tz='UTC').timestamp()*1000)
    if start>=end or a.limit is not None and a.limit<1:p.error('invalid range/limit')
    build(a.cache,a.manifest_5m,a.manifest_1d,universe(a.universe,a.limit),a.out,start,end,a.limit is not None);print('FLOW_HISTORY_V13_COMPLETE')
if __name__=='__main__':main()

import gzip,json
import pandas as pd
import numpy as np

def read_rows(paths,limit=150000):
    from collections import deque
    rows=deque(maxlen=limit); warnings=[]
    for path in paths:
        try:
            with gzip.open(path,'rt') as f:
                for line in f:
                    try: rows.append(json.loads(line))
                    except ValueError: warnings.append(f'{path.name}: invalid JSON')
        except (EOFError,OSError) as e: warnings.append(f'{path.name}: {type(e).__name__}')
    return list(rows),warnings

def features(rows,res='1s',n=20):
    df=pd.DataFrame([r for r in rows if r.get('status')=='live'])
    if df.empty:return df
    df=df.sort_values('available_ns').drop_duplicates('available_ns'); df['time']=pd.to_datetime(df.available_ns,unit='ns',utc=True)
    df['rx_ms']=(df.recv_ns-df.event_ms*1000000)/1e6;df['proc_ms']=(df.available_ns-df.recv_ns)/1e6;df['total_ms']=df.rx_ms+df.proc_ms
    df['segment']=(df.session.ne(df.session.shift()) | df.time.diff().gt(pd.Timedelta(seconds=1))).cumsum()
    out=[]
    for _,g in df.groupby('segment'):
        g=g.set_index('time'); z=g.resample(res,label='right',closed='right').last(); z=z[z.available_ns.notna()].copy()
        o=z[f'obi_{n}']; dt=z.index.to_series().diff().dt.total_seconds(); z['velocity']=o.diff()/dt;z['acceleration']=z.velocity.diff()/dt
        sign=np.sign(o); flip=sign.ne(sign.shift()); z['flip']=flip & sign.shift().notna() & sign.ne(0) & sign.shift().ne(0)
        z['persistence_s']=(z.index.to_series()-z.index.to_series().groupby(flip.cumsum()).transform('first')).dt.total_seconds();z['bid_change']=z[f'bid_{n}'].diff();z['ask_change']=z[f'ask_{n}'].diff()
        out.append(z)
    return pd.concat(out).sort_index()

def flow(rows,res):
    records=[];segment=0
    for r in rows:
        if r.get('kind')=='disconnect':segment+=1;continue
        if r.get('gap'):segment+=1
        e=r.get('data',{})
        if not all(k in e for k in ('q','m','p','a')):continue
        records.append((r['recv_ns'],float(e['p']),float(e['q'])*(-1 if e['m'] else 1),segment,e['a']))
    if not records:return pd.DataFrame()
    d=pd.DataFrame(records,columns=['ns','price','delta','segment','id']).drop_duplicates('id').sort_values('ns');d.index=pd.to_datetime(d.ns,unit='ns',utc=True)
    out=[]
    for s,g in d.groupby('segment'):
        r=g.resample(res,label='right',closed='right'); z=r.price.ohlc();z['delta']=r.delta.sum(min_count=1);z=z.dropna(subset=['close']);z['cvd']=z.delta.cumsum();z['segment']=s;out.append(z)
    return pd.concat(out).sort_index()

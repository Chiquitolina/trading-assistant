"""V3.1 causal structural behavior research; immutable V3 parent."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.quant_features_lux_horizontal_v1 import STEP,sha,validate
from engine.live.data.quant_features_lux_horizontal_v3 import VERSION as PARENT,HORIZONS
VERSION='UQ_LUX_HORIZONTAL_V31'


def ratio(a,b):
    return a/b if np.isfinite(a) and np.isfinite(b) and b>0 else np.nan


def span(w):
    return 100*(w.high.max()/w.low.min()-1) if len(w) else np.nan


def pre_features(b,e):
    """b ends at the previous closed candle, never the activation candle."""
    p=float(b.close.iloc[-1]); z=float(e.focus_center); lo=float(e.focus_low); hi=float(e.focus_high)
    r={}; tr=np.maximum(b.high-b.low,np.maximum(abs(b.high-b.close.shift()),abs(b.low-b.close.shift())))/b.close.shift()*100
    for h in (2,6,12,24):
        n=h*2; a=b.iloc[-n:]; old=b.iloc[-2*n:-n] if len(b)>=2*n else b.iloc[:0]
        ok=len(a)==n
        r[f'base_range_{h}h_pct']=span(a) if ok else np.nan
        r[f'range_ratio_{h}h']=ratio(span(a),span(old)) if ok and len(old)==n else np.nan
        r[f'atr_ratio_{h}h']=ratio(tr.iloc[-n:].mean(),tr.iloc[-2*n:-n].mean()) if len(b)>=2*n+1 else np.nan
        r[f'volume_ratio_pre_{h}h']=ratio(a.quote_volume.median(),old.quote_volume.median()) if ok and len(old)==n else np.nan
    # Longest suffix among discrete windows below a fixed 3% high-low range.
    windows=[h for h in (1,2,3,4,6,8,12,24) if len(b)>=2*h]
    r['base_hours_3pct']=max([h for h in windows if span(b.iloc[-2*h:])<=3]+[0]) if windows else np.nan
    # Known lifetime only. No projection back before the first detection.
    w=b[b.close_ms>=int(e.focus_first_seen_ms)]
    if len(w):
        below=w.close<lo; above=w.close>hi; prev_above=above.cummax().shift(fill_value=False)
        lost=below & prev_above
        r['lost_support_pre']=bool(lost.any())
        r['known_above_closes']=int(above.sum());r['known_below_closes']=int(below.sum())
        r['touch_runs']=int(((w.low<=hi)&(w.high>=lo)&~((w.low<=hi)&(w.high>=lo)).shift(fill_value=False)).sum())
        # Lowest low AFTER a known above-to-below transition, else all known life.
        q=w.loc[lost[lost].index[0]:] if lost.any() else w
        mn=float(q.low.min());r['depth_below_level_pct']=max(0.,100*(1-mn/z));r['recovery_from_low_pct']=100*(p/mn-1)
    else:
        r.update(lost_support_pre=False,known_above_closes=0,known_below_closes=0,touch_runs=0,depth_below_level_pct=np.nan,recovery_from_low_pct=np.nan)
    r['behavior']='RECLAIM' if r['lost_support_pre'] else ('CONTINUATION' if np.isfinite(e.return_24h_pct) and e.return_24h_pct>0 else ('OTHER' if np.isfinite(e.return_24h_pct) else 'UNKNOWN'))
    return r


def enrich(e,bars):
    rows=[]
    for s,g in e.groupby('symbol',sort=True):
        b=validate(bars[s]); idx={int(t):i for i,t in enumerate(b.close_ms)};starts=np.maximum.accumulate(np.where(b.close_ms.diff().ne(STEP),np.arange(len(b)),0))
        for x in g.sort_values('signal_ms').itertuples(index=False):
            i=idx[int(x.signal_ms)]
            if i==0 or b.close_ms.iloc[i-1]!=x.asof_ms or x.signal_ms-x.asof_ms!=STEP:raise ValueError('Invalid PRE cutoff')
            w=b.iloc[int(starts[i]):i]
            if w.empty or not np.isclose(w.close.iloc[-1],x.pre_close):raise ValueError('Invalid PRE')
            rows.append(dict(event_id=x.event_id,**pre_features(w,x)))
    q=e.merge(pd.DataFrame(rows),on='event_id',validate='one_to_one').sort_values(['symbol','signal_ms']).reset_index(drop=True)
    # Causal contiguous activation runs: any gap >30m starts a new episode.
    start=q.groupby('symbol').signal_ms.diff().ne(STEP)
    q['episode_start_ms']=q.signal_ms.where(start).groupby(q.symbol).ffill().astype('int64')
    q['episode_id']=q.symbol+':'+q.episode_start_ms.astype(str)
    q['episode_position']=q.groupby('episode_id').cumcount()+1
    return q


def select(q,cooldown):
    """First eligible event, no replacement by a later stronger signal. Per symbol."""
    if cooldown==-1:return q.sort_values('signal_ms').drop_duplicates('episode_id').copy()
    if cooldown<0:raise ValueError('Invalid cooldown')
    ids=[]
    for _,g in q.groupby('symbol',sort=True):
        last=None
        for x in g.sort_values('signal_ms').itertuples(index=False):
            if last is None or x.signal_ms-last>=cooldown*60000:
                ids.append(x.event_id);last=x.signal_ms
    return q[q.event_id.isin(ids)].copy()


def cohorts(e):
    v=e[e.volume_ratio>=4];a=v[v.focus_age_hours>=24];b=v[v.range_6h_pct<=3];ab=a[a.range_6h_pct<=3]
    return {'ALL':e,'VOL4':v,'AGE24':a,'BASE3':b,'AGE24_BASE3':ab,'VOL4_CONTRACTION':v[(v.atr_ratio_6h<=.75)&(v.volume_ratio_pre_6h<=.75)],'VOL4_RECLAIM':v[v.behavior=='RECLAIM'],'VOL4_CONTINUATION':v[v.behavior=='CONTINUATION'],'VOL4_OTHER':v[v.behavior=='OTHER']}


def stats(e,o):
    rows=[]
    for rule,q in cohorts(e).items():
        for cd in (-1,0,60,120,240):
            a=select(q,cd);y=o[o.event_id.isin(a.event_id)]
            for scope,s in [('ALL',y)]+list(y.groupby('symbol')):
                for h,k in s.groupby('horizon_min'):
                    z=k[k.status=='OK'];n=len(z)
                    rows.append(dict(rule=rule,cooldown_min=cd,scope=scope,horizon_min=h,selected=len(k),evaluable=n,censored=len(k)-n,mean_pct=z.net_pct.mean(),median_pct=z.net_pct.median(),positive_pct=100*(z.net_pct>0).mean() if n else np.nan,mean_without_best_pct=z.net_pct.drop(z.net_pct.idxmax()).mean() if n>1 else np.nan))
    return pd.DataFrame(rows)


def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--out',required=True);a=p.parse_args();src=Path(a.run);out=Path(a.out);m=json.loads((src/'summary.json').read_text())
    if m.get('version')!=PARENT or m.get('phase')!='COMPLETE':raise ValueError('Complete V3 required')
    for name,digest in m['hashes'].items():
        if sha(src/name)!=digest:raise ValueError('Hash mismatch '+name)
    e=pd.read_csv(src/'events.csv.gz');o=pd.read_csv(src/'outcomes.csv.gz');j=pd.read_csv(src/'members.csv.gz');bars={s:pd.read_csv(src/f'{s}_bars.csv.gz') for s in m['symbols']}
    if e.event_id.duplicated().any() or o.duplicated(['event_id','horizon_min']).any() or set(o.event_id)!=set(e.event_id) or set(j.event_id)!=set(e.event_id) or len(o)!=len(e)*len(HORIZONS):raise ValueError('Parent reconciliation')
    q=enrich(e,bars);s=stats(q,o);out.mkdir(parents=True,exist_ok=False)
    import shutil
    r=dict(version=VERSION,phase='COMPLETE',source_v3=str(src),source_manifest_sha256=sha(src/'summary.json'),symbols=m['symbols'],fee_bps=m['fee_bps'],slip_bps=m['slip_bps'],horizons=HORIZONS,events=len(q),hashes={})
    for name in ['members.csv.gz','outcomes.csv.gz']+[f'{s}_bars.csv.gz' for s in bars]:shutil.copyfile(src/name,out/name);r['hashes'][name]=sha(out/name)
    for name,f in [('events.csv.gz',q),('stats.csv',s)]:f.to_csv(out/name,index=False);r['hashes'][name]=sha(out/name)
    (out/'summary.json').write_text(json.dumps(r,indent=2));print(VERSION+'_COMPLETE',len(q),flush=True)
if __name__=='__main__':main()

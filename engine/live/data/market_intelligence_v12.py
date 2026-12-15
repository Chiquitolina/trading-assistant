"""Read-only context over V1.1 observed snapshots or reconstructed history.
No strategy permissions; exact expected boundary, no stale fallback.
"""
from bisect import bisect_right
from contextlib import closing
from pathlib import Path
import json, math, sqlite3
import pandas as pd
from engine.live.data.market_intelligence_v1 import TF, MIN
from engine.live.data.market_intelligence_live_v11 import boundary

UNKNOWN='N/D'; MIXED='MIXED / TRANSITION'
COLORS={'BEARISH EXPANSION':'#ef6066','BEARISH':'#bc555c','BEARISH ALIGNED':'#bc555c','BULLISH EXPANSION':'#35b798','BULLISH':'#279478','BULLISH ALIGNED':'#279478','BEARISH RECOVERY':'#e3b35b','BULLISH CONTRACTION':'#e3b35b',MIXED:'#999fa7',UNKNOWN:'#484d55'}

def num(x):
    try:
        y=float(x);return y if math.isfinite(y) else None
    except (ValueError,TypeError):return None

def breadth(r):
    v=num(r.get('breadth'))
    if v is not None:return v,'Flow'
    v=num(r.get('directional_breadth'))
    return (v,'Direccional') if v is not None else (None,UNKNOWN)

def frame_context(r):
    btc=num(r.get('return_pct')); b,kind=breadth(r); rv=num(r.get('median_relative_volume')); med=num(r.get('median_return_pct')); delta=num(r.get('breadth_delta_pp'))
    # All three inputs required. Directional-only breadth is not interchangeable.
    cov=num(r.get('coverage_pct')); valid=not r.get('pilot') and cov is not None and cov>=95 and kind=='Flow' and all(v is not None for v in (btc,b,rv,med))
    state=UNKNOWN; direction=0; intensity=None
    if valid:
        # Symmetric descriptive thresholds, not calibrated or fitted to returns.
        intensity=abs(b-50)*2
        if btc<0 and b<40 and med<0:direction=-1;state='BEARISH EXPANSION' if b<=30 and rv>=1.2 else 'BEARISH'
        elif btc>0 and b>60 and med>0:direction=1;state='BULLISH EXPANSION' if b>=70 and rv>=1.2 else 'BULLISH'
        else:state=MIXED
    return dict(state=state,direction=direction,valid=valid,btc=btc,breadth=b,breadth_kind=kind,volume=rv,median_return=med,delta=delta,intensity=intensity,coverage=cov)

def global_context(rows):
    # Only 1h/4h/1D required; 5m/15m/30m/7D remain visible independently.
    f={tf:frame_context(rows.get(tf,{})) for tf in TF};core=[f[k] for k in ('1h','4h','1D')];allvalid=[x for x in f.values() if x['valid']]
    out={'state':UNKNOWN,'alignment':None,'valid_frames':len(allvalid),'bull_frames':sum(x['direction']==1 for x in allvalid),'bear_frames':sum(x['direction']==-1 for x in allvalid),'divergence':None,'intensity':None}
    if allvalid:
        out['alignment']=100*sum(x['direction'] for x in allvalid)/len(allvalid)
        out['divergence']=out['bull_frames']>0 and out['bear_frames']>0
    if not all(x['valid'] for x in core):return out
    h,d4,d=core;out['intensity']=sum(x['intensity'] for x in core)/3
    if d['direction']==-1 and d4['direction']==-1 and h['direction']==1:out['state']='BEARISH RECOVERY'
    elif d['direction']==1 and d4['direction']==1 and h['direction']==-1:out['state']='BULLISH CONTRACTION'
    elif all(x['direction']==-1 for x in core):out['state']='BEARISH EXPANSION' if sum(x['state']=='BEARISH EXPANSION' for x in core)>=2 else 'BEARISH ALIGNED'
    elif all(x['direction']==1 for x in core):out['state']='BULLISH EXPANSION' if sum(x['state']=='BULLISH EXPANSION' for x in core)>=2 else 'BULLISH ALIGNED'
    else:out['state']=MIXED
    return out

class Context:
    def __init__(self,frames,observed=False,settle=75,status=None):
        self.frames=frames;self.observed=observed;self.settle=settle*1000 if observed else 0;self.status=status or {}
    @classmethod
    def live(cls,path,start,end):
        frames={tf:{} for tf in TF};status={}
        if not Path(path).is_file():return cls(frames,True,status=status)
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
            r=db.execute('SELECT payload FROM status WHERE id=1').fetchone();status=json.loads(r[0]) if r else {}
            for tf in TF:
                lo=boundary(start-int(status.get('settle',75))*1000,tf)
                # All revisions retained, no future observed snapshot may rewrite the past.
                for c,o,p in db.execute('SELECT close_ms,observed_ms,payload FROM snapshots WHERE tf=? AND close_ms>=? AND close_ms<=? AND observed_ms<=? ORDER BY close_ms,observed_ms',(tf,lo,end,end)):
                    v=json.loads(p);v.update(close_ms=c,observed_ms=o)
                    if v.get('pilot'):continue
                    bucket=frames[tf].setdefault(c,([],[]));bucket[0].append(o);bucket[1].append(v)
        return cls(frames,True,status.get('settle',75),status)
    @classmethod
    def historical(cls,path):
        frames={tf:{} for tf in TF}
        for tf in TF:
            p=Path(path)/f'{tf}.csv.gz'
            if p.is_file():
                f=pd.read_csv(p).set_index('close_ms');frames[tf]=f.to_dict('index')
        return cls(frames)
    def at(self,tf,t):
        c=boundary(t-self.settle,tf);r=self.frames.get(tf,{}).get(c)
        if r is None:return {}
        if self.observed:
            i=bisect_right(r[0],t)-1
            return r[1][i] if i>=0 else {}
        return dict(r,close_ms=c)
    def rows(self,t):return {tf:self.at(tf,t) for tf in TF}
    def timeline(self,start,end,tf='1h'):
        step=TF[tf]*MIN;first=boundary(start,tf); first+=step if first<start else 0
        records=[];last=None;run_start=None
        for t in range(first,end+1,step):
            rows=self.rows(t);g=global_context(rows);r=rows[tf]; state=g['state']
            if state==UNKNOWN:run_start=None;transition=None
            elif last is None or last==UNKNOWN:run_start=t;transition=None
            elif state!=last:run_start=t;transition=f'{last} → {state}'
            else:transition=None
            records.append(dict(time_ms=t,btc_price=r.get('btc_price',r.get('price')),breadth=r.get('breadth'),volume=r.get('median_relative_volume'),median_return=r.get('median_return_pct'),weakness=r.get('negative_high_volume_pct'),coverage=r.get('coverage_pct'),transition=transition,persistence_min=(t-run_start)/MIN if run_start is not None else None,**g));last=state
        return pd.DataFrame(records)

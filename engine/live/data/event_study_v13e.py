"""V1.3-E.2: offline event study, same causal timing as E.1 inspector.
No source writes, no orders, no portfolio assumption. All costs in round-trip bps.
"""
import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data.event_performance_v13e import HORIZONS, MIN, decision_ms, measure
from engine.live.data.market_divergence_v13c import connect_ro, RULE
from engine.live.data.market_intelligence_v1 import load_bars, TF

GROUPS={'overall':['horizon_min'], 'families':['tf','side','evidence','horizon_min'],
        'monthly':['month','horizon_min'], 'family_monthly':['tf','side','evidence','month','horizon_min'],
        'family_split':['tf','side','evidence','period','horizon_min']}


def read_events(path):
    with closing(connect_ro(path)) as db:
        meta=db.execute('SELECT mode,rule FROM metadata WHERE id=1').fetchone()
        status=json.loads(db.execute('SELECT payload FROM status WHERE id=1').fetchone()[0])
        if meta!=('HISTORICAL',RULE) or status.get('state')!='COMPLETE':
            raise ValueError('require completed frozen V1.3-C HISTORICAL database')
        events=[]
        for eid,tf,available,recorded,payload in db.execute('SELECT event_id,tf,available_ms,recorded_ms,payload FROM events ORDER BY available_ms,event_id'):
            e=json.loads(payload)
            if (e['event_id'],e['tf'],e['available_ms'],e['recorded_ms'])!=(eid,tf,available,recorded) or e.get('origin')!='RECONSTRUCTED' or e.get('rule')!=RULE or tf not in TF or e.get('evidence') not in ('CVD','BREADTH','CVD + BREADTH') or not e['pivot1_ms']<e['pivot2_ms']<e['confirmation_ms']<=available:
                raise ValueError(f'invalid event {eid}')
            events.append(e)
        if not events:raise ValueError('no historical events')
        return events,status


def evaluate(bars,events,delay_seconds=0,normal_bps=10.,stress_bps=30.,asof_ms=None):
    if delay_seconds<0 or not np.isfinite([normal_bps,stress_bps,delay_seconds]).all() or not 0<=normal_bps<=stress_bps:raise ValueError('invalid costs/latency')
    t=bars.close_ms.to_numpy();asof=int(t[-1]) if asof_ms is None else min(int(t[-1]),int(asof_ms));rows=[]
    for e in events:
        decision=decision_ms(e);entry=(int(decision+delay_seconds*1000)//MIN+1)*MIN
        # Slice before invoking E.1 to avoid rescanning the entire tape for every event.
        b=bars.iloc[np.searchsorted(t,entry,side='right'):np.searchsorted(t,min(asof,entry+max(HORIZONS)*MIN),side='right')]
        result=measure(b,e,asof,delay_seconds,HORIZONS)
        month=pd.Timestamp(decision,unit='ms',tz='UTC').strftime('%Y-%m')
        period='SEP_OCT' if month in ('2026-09','2026-10') else 'NOV_DEC' if month in ('2026-11','2026-12') else 'OTHER'
        common={k:e[k] for k in ('event_id','tf','side','evidence','available_ms','confirmation_ms','pivot1_ms','pivot2_ms')}
        common.update(decision_ms=decision,entry_ms=result['entry_ms'],entry_price=result['entry_price'],month=month,period=period)
        for r in result['rows']:
            gross=r['return_pct']
            rows.append(dict(common,**r,net_normal_pct=None if gross is None else gross-normal_bps/100.,net_stress_pct=None if gross is None else gross-stress_bps/100.))
    return pd.DataFrame(rows)


def summarize(rows,keys):
    out=[]
    for group,all_rows in rows.groupby(keys,sort=True,dropna=False):
        if not isinstance(group,tuple):group=(group,)
        valid=all_rows[all_rows.state=='OK'];r=dict(zip(keys,group));n=len(valid)
        r.update(events=len(all_rows),valid=n,pending=int((all_rows.state=='PENDING').sum()),missing=int((all_rows.state=='MISSING_DATA').sum()))
        for column in ('return_pct','net_normal_pct','net_stress_pct','mfe_pct','mae_pct'):
            x=valid[column];r['mean_'+column]=float(x.mean()) if n else None;r['median_'+column]=float(x.median()) if n else None
        for name,column in [('gross','return_pct'),('normal','net_normal_pct'),('stress','net_stress_pct')]:
            x=valid[column];r['win_'+name+'_pct']=float((x>0).mean()*100) if n else None
            # Profit factor on per-event percentage returns; NOT a portfolio PF.
            loss=-x[x<0].sum();r['pf_'+name]=float(x[x>0].sum()/loss) if loss>0 else None
        r['mfe_ge_050_pct']=float((valid.mfe_pct>=.5).mean()*100) if n else None
        r['mae_le_minus050_pct']=float((valid.mae_pct<=-.5).mean()*100) if n else None
        out.append(r)
    return pd.DataFrame(out)


def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',required=True);p.add_argument('--btc-bars',required=True);p.add_argument('--out',required=True);p.add_argument('--delay-seconds',type=float,default=0);p.add_argument('--normal-bps',type=float,default=10);p.add_argument('--stress-bps',type=float,default=30);a=p.parse_args()
    events,status=read_events(a.db);bars=load_bars(a.btc_bars);out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    if (out/'manifest.json').exists():raise ValueError('output already complete; choose a new directory')
    print('EVENT_STUDY_INPUT',len(events),'events',len(bars),'BTC minutes',flush=True)
    rows=evaluate(bars,events,a.delay_seconds,a.normal_bps,a.stress_bps);rows.to_csv(out/'event_outcomes.csv.gz',index=False)
    for name,keys in GROUPS.items():
        summary=summarize(rows,keys);summary.to_csv(out/(name+'.csv'),index=False)
        if name=='overall':print(summary[['horizon_min','events','valid','pending','missing','mean_return_pct','mean_net_normal_pct','mean_net_stress_pct','win_normal_pct']].to_string(index=False),flush=True)
    manifest=dict(schema='event_study_v13e2',rule=RULE,events=len(events),outcomes=len(rows),states=rows.state.value_counts().to_dict(),horizons=list(HORIZONS),delay_seconds=a.delay_seconds,normal_roundtrip_bps=a.normal_bps,stress_roundtrip_bps=a.stress_bps,btc_sha256=sha(a.btc_bars),events_db_sha256=sha(a.db),btc_first_close_ms=int(bars.close_ms.iloc[0]),btc_last_close_ms=int(bars.close_ms.iloc[-1]),source_status=status,limitations=['Fixed current universe; survivorship bias','Historical availability at candle close; simulated next minute open','Round trip costs flat percentage of entry; funding excluded','Overlapping events; no portfolio simulation or independent observations','Calendar split descriptive, not untouched out-of-sample','No matched controls; no demonstrated predictive edge'])
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2,allow_nan=False));print('EVENT_STUDY_V13E2_COMPLETE',out,flush=True)

if __name__=='__main__':main()

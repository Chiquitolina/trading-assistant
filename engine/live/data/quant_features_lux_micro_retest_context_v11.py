"""Extra offline context for V1.1, using frozen parent and causal active memory at decision.
Context cohorts pre-specified; paired comparisons conditional on future retest are diagnostic only.
"""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m
from engine.live.data.quant_features_lux_micro_retest_v11 import H,TES

def add_context(b,e,parents):
    z=v.aggregate(b,5);t=z.close_ms.to_numpy();h=z.high.to_numpy();l=z.low.to_numpy();mem=v.Memory(5);ix=0;rooms=[]
    e=e.sort_values(['decision_ms','event_id']).reset_index(drop=True); known={(str(x.episode_id),int(x.signal_ms),str(x.rule)) for x in parents.itertuples(index=False) if x.rule in ('B_MICRO','B_COMP_120')}
    for x in e.itertuples(index=False):
        while ix<len(t) and t[ix]<=x.decision_ms:
            mem.update(ix,t,h,l);ix+=1
        obstacles=[(a['low'] if x.direction==1 else a['high']) for a in mem.active() if a['level_id']!=x.level_id and a['side']==x.direction and (a['low']>x.close if x.direction==1 else a['high']<x.close)]
        rooms.append((min(abs(p-x.close) for p in obstacles)/x.close*100 if obstacles else np.nan,len(obstacles),int(t[ix-1]) if ix else -1))
    e[['room_decision_pct','room_obstacles','room_available_ms']]=pd.DataFrame(rooms,index=e.index);e['b_micro']=[(str(x.episode_id),int(x.break_ms),'B_MICRO') in known for x in e.itertuples(index=False)];e['b_comp120']=[(str(x.episode_id),int(x.break_ms),'B_COMP_120') in known for x in e.itertuples(index=False)];return e

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--pilot',required=True);ap.add_argument('--run',required=True);ap.add_argument('--out',required=True);a=ap.parse_args();p=Path(a.pilot);o=Path(a.run);out=Path(a.out);man=json.loads((o/'manifest.json').read_text());assert v.sha(p/'manifest.json')==man['parent_manifest'];assert all(v.sha(o/n)==h for n,h in man['hashes'].items());out.mkdir(parents=True,exist_ok=False)
    b=pd.read_csv(p/'bars_1m.csv.gz');e=add_context(b,pd.read_csv(o/'signals.csv.gz'),pd.read_csv(p/'signals.csv.gz'));assert (e.room_available_ms<=e.decision_ms).all();e.to_csv(out/'context_signals.csv.gz',index=False)
    start,split,end=map(v.ms,(man['start'],man['split'],man['end']));price=e[~e.rule.str.contains('FLOW')]; rows=[]; paired=[]
    for cohort,ee in [('B_MICRO',price[price.b_micro]),('B_COMP_120',price[price.b_comp120]),('PIVOT_CLUSTER',price[price.family=='PIVOT_CLUSTER']),('ROOM_GE_0_5',price[price.room_decision_pct>=.5])]:
        for (tf,rule,d),g in ee.groupby(['trigger_tf','rule','direction']):
            g=g.sort_values(['entry_ms','event_id']).reset_index(drop=True);ds=g.direction.to_numpy();ts=g.entry_ms.to_numpy();p0=m.path_arrays(b,g,H)
            for tp,sl,te in [(0.,0.,te) for te in TES]+[m.BASE]:
                en,ex,mins,reason,amb,mfe,mae=m.outcomes(p0,ds,tp,sl,te)
                for per,loc,duration in [('CONTINUOUS',np.arange(len(g)),(end-start)/v.MIN),('DEV',np.flatnonzero(g.period=='DEV'),(split-start)/v.MIN),('CHECK',np.flatnonzero(g.period=='CHECK'),(end-split)/v.MIN)]:
                    if not len(loc):continue
                    ix=m.choose(ts[loc],ts[loc]+mins[loc]*v.MIN)
                    for cost,fees in m.COSTS.items():
                        ret=m.net_pct(en,ex,ds,*fees);rows.append(dict(cohort=cohort,trigger_tf=tf,rule=rule,direction=d,period=per,cost=cost,tp=tp,sl=sl,te=te,**m.metrics(ret[loc],ix,mins[loc],amb[loc],ts[loc],duration)))
    pd.DataFrame(rows).to_csv(out/'context_matrix.csv.gz',index=False)
    # Paired, independent trades on the identical root conditional on a later retest: NOT implementable at breakout.
    for tf in (1,3,5):
        b0=price[(price.trigger_tf==tf)&(price.rule=='BREAK')].set_index('root_id')
        for rule in ('TOUCH','DEFEND','CONFIRM','SWEEP_RECLAIM'):
            for d in (-1,1):
                g=price[(price.trigger_tf==tf)&(price.rule==rule)&(price.direction==d)].sort_values('root_id').reset_index(drop=True)
                if not len(g):continue
                g0=b0.loc[g.root_id].reset_index();assert (g0.direction.to_numpy()==g.direction.to_numpy()).all()
                for tp,sl,te in [m.BASE,(0.,0.,45)]:
                    rr=[]
                    for z in (g0,g):
                        en,ex,*_=m.outcomes(m.path_arrays(b,z,H),z.direction.to_numpy(),tp,sl,te);rr.append(m.net_pct(en,ex,z.direction.to_numpy(),*m.COSTS['base']))
                    diff=rr[1]-rr[0];paired.append(dict(trigger_tf=tf,rule=rule,direction=d,tp=tp,sl=sl,te=te,n=len(g),mean_break_pct=rr[0].mean(),mean_retest_pct=rr[1].mean(),mean_difference_pct=diff.mean(),median_difference_pct=np.median(diff),pct_retest_better=100*(diff>0).mean()))
    pd.DataFrame(paired).to_csv(out/'paired_diagnostic.csv',index=False);m.save_json(out/'manifest.json',dict(status='EXPLORATORY_CONTEXT',parent_retest_manifest=v.sha(o/'manifest.json'),rows=len(rows),paired_rows=len(paired),limits='ROOM at decision from active 5m levels excluding own ID; absent obstacle is NaN, not infinite room. B family membership fixed at break. Paired results conditioned on later retest, no portfolio, diagnostic only. No full TP/SL grid in context cohorts.',hashes={x.name:v.sha(x) for x in out.iterdir() if x.is_file()}));print('CONTEXT COMPLETE',len(rows),len(paired))
if __name__=='__main__':main()

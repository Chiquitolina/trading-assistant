"""Offline V1.2 pilot. Frozen V1.1 signals, causal 5m context."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m
from engine.live.data.quant_features_lux_micro_retest_v11 import TES,H
RULES=('TOUCH','DEFEND','CONFIRM','SWEEP_RECLAIM','FAIL_RETEST','FAIL_CONFIRM')
def features(b):
    z=v.aggregate(b,5).reset_index(drop=True);c=z.close;q=z.quote_volume
    for w in (15,30,60,120,240):z[f'ret{w}']=100*(c/c.shift(w//5)-1)
    for w in (60,120,240):
        z[f'dd{w}']=100*(c/z.high.rolling(w//5).max()-1);z[f'runup{w}']=100*(c/z.low.rolling(w//5).min()-1)
    for p in (6,9,14,21):z[f'rsi{p}']=v.wilder(c.to_numpy(),p)
    z['rsi_min60']=z.rsi6.rolling(12).min();z['rsi_max60']=z.rsi6.rolling(12).max();z['vol_climax60']=(q/q.shift().rolling(12).median().replace(0,np.nan)).rolling(12).max()
    h,l,r=z.high.to_numpy(),z.low.to_numpy(),z.rsi6.to_numpy();bull=np.full(len(z),np.nan);bear=bull.copy();lastl=lasth=None
    for j in range(4,len(z)):
        i=j-2
        if np.isfinite(r[i]) and l[i]<min(l[i-2:i]) and l[i]<min(l[i+1:i+3]):
            if lastl is not None and i-lastl<=48 and l[i]<l[lastl] and r[i]>r[lastl]:bull[j]=z.close_ms.iloc[j]
            lastl=i
        if np.isfinite(r[i]) and h[i]>max(h[i-2:i]) and h[i]>max(h[i+1:i+3]):
            if lasth is not None and i-lasth<=48 and h[i]>h[lasth] and r[i]<r[lasth]:bear[j]=z.close_ms.iloc[j]
            lasth=i
    z['bull_div_ms']=pd.Series(bull).ffill();z['bear_div_ms']=pd.Series(bear).ffill();return z

def attach(b,e):
    z=features(b);cols=[k for k in z if k not in ('close_ms','open','high','low','close','volume','quote_volume')];t=z.close_ms.to_numpy();e=e.reset_index(drop=True).copy()
    for name,field,side in [('anchor','first_anchor_ms','left'),('pre','break_ms','left'),('decision','decision_ms','right')]:
        idx=np.searchsorted(t,e[field].to_numpy(),side=side)-1;ok=idx>=0;a=z.iloc[np.maximum(idx,0)][['close_ms']+cols].reset_index(drop=True).astype(float);a.loc[~ok,:]=np.nan;a.columns=[name+'_'+k for k in a];e=pd.concat([e,a],axis=1)
    d=e.direction
    for w in (15,30,60,120,240):e[f'pre_adverse{w}']=-d*e[f'pre_ret{w}']
    for w in (60,120,240):e[f'pre_excursion{w}']=np.where(d==1,-e[f'pre_dd{w}'],e[f'pre_runup{w}'])
    e['anchor_adverse120']=-d*e.anchor_ret120;e['pre_extreme']=np.where(d==1,e.pre_rsi_min60<=15,e.pre_rsi_max60>=85);e['pre_divergence']=np.where(d==1,e.pre_bull_div_ms,e.pre_bear_div_ms);e['pre_div_recent']=(e.pre_close_ms-e.pre_divergence).between(0,60*v.MIN);e['room_target']=e.close*(1+d*e.room_decision_pct/100)
    assert ((e.pre_close_ms<e.break_ms)|e.pre_close_ms.isna()).all() and ((e.anchor_close_ms<e.first_anchor_ms)|e.anchor_close_ms.isna()).all() and ((e.decision_close_ms<=e.decision_ms)|e.decision_close_ms.isna()).all()
    return e

def masks(e):
    room=e.room_decision_pct>=.5;opp=e.pre_adverse120>=1;ext=e.pre_extreme;climax=e.pre_vol_climax60>=3
    return {'ALL':pd.Series(True,index=e.index),'ROOM':room,'PRE30_GE_0_5':e.pre_adverse30>=.5,'PRE60_GE_1':e.pre_adverse60>=1,'PRE120_GE_1':opp,'PRE240_GE_2':e.pre_adverse240>=2,'ANCHOR120_GE_1':e.anchor_adverse120>=1,'EXCURSION120_GE_2':e.pre_excursion120>=2,'RSI_EXTREME':ext,'VOL_CLIMAX':climax,'RSI_DIV':e.pre_div_recent,'ROOM_PRE120':room&opp,'ROOM_RSI':room&ext,'ROOM_CLIMAX':room&climax,'ROOM_PRE120_RSI':room&opp&ext,'ROOM_PRE120_CLIMAX':room&opp&climax,'ROOM_EXCURSION120':room&(e.pre_excursion120>=2)}

def evaluate(b,e,man,out,full):
    start,split,end=map(v.ms,(man['start'],man['split'],man['end']));rows=[];led=[]
    for cohort,mask in masks(e).items():
        for (tf,rule,d),g in e[mask].groupby(['trigger_tf','rule','direction']):
            g=g.sort_values(['entry_ms','event_id']).reset_index(drop=True);ds=g.direction.to_numpy();ts=g.entry_ms.to_numpy();p=m.path_arrays(b,g,H);periods=[('CONTINUOUS',np.arange(len(g)),(end-start)/v.MIN),('DEV',np.flatnonzero(g.period=='DEV'),(split-start)/v.MIN),('CHECK',np.flatnonzero(g.period=='CHECK'),(end-split)/v.MIN)]
            configs=[(0.,0.,te) for te in TES]+[m.BASE]
            if full and tf==5 and rule=='SWEEP_RECLAIM' and cohort in ('ROOM','ROOM_PRE120','ROOM_RSI','ROOM_PRE120_RSI'):
                configs += [(tp,sl,te) for tp in (0.,)+m.FULL_TP for sl in (0.,)+m.FULL_TP for te in TES if (tp or sl) and (tp,sl,te)!=m.BASE]
            for tp,sl,te in configs:
                en,ex,mins,reason,amb,mfe,mae=m.outcomes(p,ds,tp,sl,te)
                for per,loc,duration in periods:
                    if not len(loc):continue
                    ix=m.choose(ts[loc],ts[loc]+mins[loc]*v.MIN)
                    for cost,fees in m.COSTS.items():
                        ret=m.net_pct(en,ex,ds,*fees);row=dict(cohort=cohort,trigger_tf=tf,rule=rule,direction=d,period=per,cost=cost,tp=tp,sl=sl,te=te,**m.metrics(ret[loc],ix,mins[loc],amb[loc],ts[loc],duration));rows.append(row)
                        if per=='CONTINUOUS' and tf==5 and rule=='SWEEP_RECLAIM' and (tp,sl,te)==(0.,0.,90):
                            q=m.ledger(g,ix,ret,ex,en,mins,reason,amb,mfe,mae);led.append(q.assign(cohort=cohort,cost=cost,tp=tp,sl=sl,te=te));row.update(m.robustness(q))
        print('COHORT',cohort,len(rows),flush=True)
    pd.DataFrame(rows).to_csv(out/'matrix.csv.gz',index=False);pd.concat(led,ignore_index=True).to_csv(out/'sweep90_ledger.csv.gz',index=False);return len(rows)

def checked(p):
    x=json.loads((p/'manifest.json').read_text())
    for n,h in x['hashes'].items():
        if v.sha(p/n)!=h:raise ValueError('Hash mismatch '+str(p/n))
    return x

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--pilot',required=True);ap.add_argument('--retest',required=True);ap.add_argument('--context',required=True);ap.add_argument('--out',required=True);ap.add_argument('--full-grid',action='store_true');a=ap.parse_args();p,r,c,o=map(Path,(a.pilot,a.retest,a.context,a.out));pm,rm,cm=map(checked,(p,r,c));assert rm['parent_manifest']==v.sha(p/'manifest.json') and cm['parent_retest_manifest']==v.sha(r/'manifest.json');o.mkdir(parents=True,exist_ok=False)
    b=v.validate(pd.read_csv(p/'bars_1m.csv.gz'));s=pd.read_csv(c/'context_signals.csv.gz');s=s[s.rule.isin(RULES)].reset_index(drop=True);e=attach(b,s);e.to_csv(o/'features.csv.gz',index=False)
    cut=v.ms('2026-11-21T12:00:00Z');prefix=s[s.decision_ms<=cut].reset_index(drop=True);e0=attach(b[b.close_ms<=cut],prefix);pd.testing.assert_frame_equal(e[e.decision_ms<=cut].reset_index(drop=True),e0,check_exact=False,rtol=1e-11,atol=1e-9)
    n=evaluate(b,e,rm,o,a.full_grid);m.save_json(o/'manifest.json',dict(version='LUX_MICRO_EXHAUSTION_V12',status='EXPLORATORY_NOT_BLIND',parents={str(k):v.sha(k/'manifest.json') for k in (p,r,c)},start=rm['start'],split=rm['split'],end=rm['end'],signals=len(e),matrix_rows=n,prefix_rows=len(e0),full_grid=a.full_grid,limits='Frozen V11 price entries only. PRE before breakout and anchor; RSI divergence on confirmed 5m price pivots; no CVD or footprint added. Same exploratory dates; no funding, x1 one slot; no independent months. Full grid restricted to four ROOM cohorts, 5m SWEEP_RECLAIM only.',hashes={x.name:v.sha(x) for x in o.iterdir() if x.is_file()}));print('V12 COMPLETE',len(e),n,len(e0),flush=True)
if __name__=='__main__':main()

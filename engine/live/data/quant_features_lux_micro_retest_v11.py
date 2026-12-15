"""Offline V1.1: frozen 5m breaks, causal closed-bar retest triggers at 5/3/1m."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as m
WAIT=60; H=120; TES=(1,3,5,10,15,20,30,45,60,90,120)

def scan(roots,b,tf,flow=None):
    t=b.close_ms.to_numpy(); h,l,c,q=[b[k].to_numpy() for k in ('high','low','close','quote_volume')];step=tf*v.MIN
    if (np.diff(t)!=step).any():raise ValueError('Gapped trigger bars')
    r=v.wilder(c,6);r14=v.wilder(c,14);tr=np.maximum(h-l,np.maximum(abs(h-np.r_[c[0],c[:-1]]),abs(l-np.r_[c[0],c[:-1]])));atr=pd.Series(tr).shift().rolling(14).mean().to_numpy();vr=q/pd.Series(q).shift().rolling(60//tf).median().to_numpy()
    rows=[];aud=[]
    for x in roots.itertuples(index=False):
        br=int(x.signal_ms);s=int(x.direction);lo=x.low;hi=x.high;touch=defend=fail=rt=rd=None;sw=False;em=set()
        start=np.searchsorted(t,br+step)
        if start>=len(t):continue
        def emit(rule,j,d,base=False):
            if rule in em:return
            em.add(rule);now=br if base else int(t[j]);p=x.close if base else c[j]
            rows.append(dict(root_id=x.event_id,event_id=f'{x.event_id}:{tf}:{rule}',level_id=x.level_id,episode_id=x.episode_id,family=x.family,first_anchor_ms=x.first_anchor_ms,level_first_known_ms=x.level_first_known_ms,center=x.center,low=lo,high=hi,break_ms=br,break_direction=s,trigger_tf=tf,rule=rule,direction=d,signal_ms=now,decision_ms=now,feature_available_ms=now,entry_ms=now+v.MIN,close=p,rsi6=x.rsi_6 if base else r[j],rsi14=x.rsi_14 if base else r14[j],volume_ratio=x.volume_ratio if base else vr[j],room_at_break_pct=x.room_pct,touch_ms=t[touch] if touch is not None else np.nan,defend_ms=t[defend] if defend is not None else np.nan,fail_ms=t[fail] if fail is not None else np.nan,reverse_touch_ms=t[rt] if rt is not None else np.nan,flow_valid=bool(flow and now in flow and flow[now]['valid']),period=x.period))
        emit('BREAK',start,s,True)
        for j in range(start,np.searchsorted(t,br+WAIT*v.MIN,side='right')):
            # Entire trigger bar must start after or at breakout close (3m not necessarily aligned).
            if t[j]-step<br:continue
            hit=h[j]>=lo and l[j]<=hi;good=c[j]>hi if s==1 else c[j]<lo;bad=c[j]<lo if s==1 else c[j]>hi;sweep=l[j]<lo if s==1 else h[j]>hi
            if fail is None:
                if hit and touch is None:touch=j;emit('TOUCH',j,s)
                if touch is not None:
                    sw=sw or sweep
                    if good and defend is None:
                        defend=j;emit('DEFEND',j,s)
                        if sw:emit('SWEEP_RECLAIM',j,s)
                    if defend is not None and j>defend and good and (c[j]>h[defend] if s==1 else c[j]<l[defend]):emit('CONFIRM',j,s)
                    if good and j>0 and ((r[j-1]<=15 and r[j]>r[j-1]) if s==1 else (r[j-1]>=85 and r[j]<r[j-1])):emit('DEFEND_RSI_RECOVERY',j,s)
                    if good and flow and int(t[j]) in flow:
                        z=flow[int(t[j])];ad='sell_quote' if s==1 else 'buy_quote';tot=z['buy_quote']+z['sell_quote'];base=z[ad+'_base'];edge=z['lower_delta_pct'] if s==1 else z['upper_delta_pct']
                        if z['valid'] and base>0 and tot>0 and z[ad]/tot>=.6 and z[ad]/base>=1.5 and abs(c[j]-c[j-1])<=.35*atr[j]:emit('DEFEND_FLOW_EFFORT',j,s)
                        if z['valid'] and s*edge<0:emit('DEFEND_FLOW_EDGE',j,s)
                        if z['valid'] and j>=3 and s*z['delta3']<0 and s*(c[j]-c[j-3])>=0:emit('DEFEND_FLOW_CVD3',j,s)
                if bad:fail=j
            else:
                if good and t[j]-t[fail]<=15*v.MIN and touch is not None and rd is None:emit('SWEEP_RECLAIM',j,s)
                if good:break
                if hit and rt is None:rt=j
                if rt is not None and bad and rd is None:rd=j;emit('FAIL_RETEST',j,-s)
                if rd is not None and j>rd and bad and (c[j]<l[rd] if s==1 else c[j]>h[rd]):emit('FAIL_CONFIRM',j,-s)
        aud.append(dict(root_id=x.event_id,trigger_tf=tf,break_ms=br,break_direction=s,stages='|'.join(sorted(em)),touch_ms=t[touch] if touch is not None else np.nan,defend_ms=t[defend] if defend is not None else np.nan,fail_ms=t[fail] if fail is not None else np.nan,reverse_touch_ms=t[rt] if rt is not None else np.nan))
    return pd.DataFrame(rows),pd.DataFrame(aud)

def prepare_flow(f,a,mode):
    if not f.close_ms.equals(a.close_ms) or not f.valid.equals(a.strict_valid if mode=='STRICT' else a.direct_valid) or (np.diff(f.close_ms)!=5*v.MIN).any():raise ValueError('Flow audit mismatch')
    f=f.copy();fields=['buy_quote','sell_quote','delta_quote','upper_delta_pct','lower_delta_pct'];f.loc[~f.valid,fields]=np.nan
    if not np.isfinite(f.loc[f.valid,fields].to_numpy()).all():raise ValueError('Invalid flow')
    for k in ('buy_quote','sell_quote'):f[k+'_base']=f[k].shift().rolling(12,min_periods=9).median()
    f['delta3']=f.delta_quote.rolling(3,min_periods=3).sum();return f.set_index('close_ms').to_dict('index')

def evaluate(b,e,start,split,end,out,full=False):
    grid=m.FULL_TP if full else m.SMALL_TP;matrix=[];ledgers=[];rob=[]
    for cohort,ee in [('PRICE',e[~e.rule.str.contains('FLOW')]),('FLOW_WINDOW',e[(e.trigger_tf==5)&(e.break_ms>split)])]:
        for (tf,rule,d),g in ee.groupby(['trigger_tf','rule','direction']):
            g=g.sort_values(['entry_ms','event_id']).reset_index(drop=True);p=m.path_arrays(b,g,H);ds=g.direction.to_numpy();ts=g.entry_ms.to_numpy();period=g.period.to_numpy()
            slices=[('CONTINUOUS',np.arange(len(g)),(end-start)/v.MIN),('DEV',np.flatnonzero(period=='DEV'),(split-start)/v.MIN),('CHECK',np.flatnonzero(period=='CHECK'),(end-split)/v.MIN)] if cohort=='PRICE' else [('CHECK',np.arange(len(g)),(end-split)/v.MIN)]
            for te in TES:
                for tp,sl in [(0.,0.)]+[(x,y) for x in grid for y in grid]:
                    en,ex,mins,reason,amb,mfe,mae=m.outcomes(p,ds,tp,sl,te);ret={cost:m.net_pct(en,ex,ds,*fees) for cost,fees in m.COSTS.items()}
                    for per,loc,duration in slices:
                        if not len(loc):continue
                        ix=m.choose(ts[loc],ts[loc]+mins[loc]*v.MIN)
                        for cost,r in ret.items():
                            row=dict(cohort=cohort,trigger_tf=int(tf),rule=rule,direction=int(d),period=per,cost=cost,tp=tp,sl=sl,te=te,**m.metrics(r[loc],ix,mins[loc],amb[loc],ts[loc],duration));matrix.append(row)
                            if (tp,sl,te) in [m.BASE,(0.,0.,45)]:
                                z=m.ledger(g.iloc[loc].reset_index(drop=True),ix,r[loc],ex[loc],en[loc],mins[loc],reason[loc],amb[loc],mfe[loc],mae[loc]);z=z.assign(cohort=cohort,simulation_period=per,cost=cost,tp=tp,sl=sl,te=te);ledgers.append(z);rob.append(dict(**row,**m.robustness(z)))
            print('MATRIX',cohort,tf,rule,d,len(g),flush=True)
    pd.DataFrame(matrix).to_csv(out/'matrix.csv.gz',index=False);pd.concat(ledgers,ignore_index=True).to_csv(out/'ledger.csv.gz',index=False);pd.DataFrame(rob).to_csv(out/'robustness.csv',index=False);return len(matrix)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--pilot',required=True);ap.add_argument('--flow');ap.add_argument('--mode',choices=('STRICT','DIRECT'),default='STRICT');ap.add_argument('--out',required=True);ap.add_argument('--full-grid',action='store_true');a=ap.parse_args();p=Path(a.pilot);out=Path(a.out);man=json.loads((p/'manifest.json').read_text());plan=json.loads((p/'plan.json').read_text())
    for n,h in man['hashes'].items():
        if v.sha(p/n)!=h:raise ValueError('Parent hash mismatch '+n)
    if plan['tf']!=5 or plan['symbol']!='BTCUSDT':raise ValueError('Expected BTC 5m parent')
    start,split,end=map(v.ms,(plan['start'],plan['split'],plan['end_exclusive']));out.mkdir(parents=True,exist_ok=False);b=v.validate(pd.read_csv(p/'bars_1m.csv.gz'));roots=pd.read_csv(p/'signals.csv.gz');roots=roots[roots.rule=='ALL_BREAK'].copy();roots['period']=np.where(roots.signal_ms<=split,'DEV','CHECK');lim=np.where(roots.period=='DEV',split,end);roots=roots[roots.signal_ms+(WAIT+H+1)*v.MIN<=lim].sort_values(['signal_ms','event_id']);assert (roots.level_first_known_ms<roots.signal_ms).all()
    f=None;flow_hashes={}
    if a.flow:
        fp=Path(a.flow);fpplan=json.loads((fp/'plan.json').read_text());assert fpplan['tf']==5 and fpplan['price']['sha256']==plan['source_files'][0]['sha256'];fn='strict_flow.csv.gz' if a.mode=='STRICT' else 'direct_flow.csv.gz'
        if a.mode=='DIRECT':
            dm=json.loads((fp/'direct_manifest.json').read_text());assert dm['status']=='RECONCILED_WITH_STRICT_EXPORT' and dm['direct_sha256']==v.sha(fp/fn) and dm['input_plan_sha256']==v.sha(fp/'plan.json')
        f=prepare_flow(pd.read_csv(fp/fn),pd.read_csv(fp/'flow_audit.csv.gz'),a.mode);flow_hashes={n:v.sha(fp/n) for n in (fn,'flow_audit.csv.gz','plan.json')}
    es=[];au=[]
    for tf in (5,3,1):
        e,aa=scan(roots,v.aggregate(b,tf),tf,f if tf==5 else None);es.append(e);au.append(aa);print('SCAN',tf,len(e),flush=True)
    e=pd.concat(es,ignore_index=True);assert (e.level_first_known_ms<e.break_ms).all() and (e.decision_ms<e.entry_ms).all();e.to_csv(out/'signals.csv.gz',index=False);pd.concat(au,ignore_index=True).to_csv(out/'episodes.csv.gz',index=False);roots.to_csv(out/'roots.csv.gz',index=False)
    n=evaluate(b,e,start,split,end,out,a.full_grid);m.save_json(out/'manifest.json',dict(version='LUX_MICRO_RETEST_V11',status='EXPLORATORY_NOT_BLIND',parent_manifest=v.sha(p/'manifest.json'),flow_mode=a.mode if f else 'NONE',flow_hashes=flow_hashes,root_count=len(roots),signals=len(e),matrix_rows=n,wait_min=WAIT,common_post_min=H,entry_delay_min=1,grid=list(m.FULL_TP if a.full_grid else m.SMALL_TP),time_exits=list(TES),start=plan['start'],split=plan['split'],end=plan['end_exclusive'],limits='Frozen 5m breaks, 1/3/5m closed-bar triggers only; no intrabar fill; no independent 1m/3m flow; bar-edge footprint proxy; room at break only; one slot x1; no funding; same exploratory dates; flow filters not matched time.',hashes={x.name:v.sha(x) for x in out.iterdir() if x.is_file()}));print('COMPLETE',n,flush=True)
if __name__=='__main__':main()

"""Optional executed-flow follow-up. Requires original V1.5.1 and archive checksums.
NOT an L2 detector. Never treats missing or rejected flow as zero.
"""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
DAY=1440*v.MIN

def sequence(contacts,bars,flow,tf):
    """ABS-A initial hypothesis; one contact per episode; PRE baseline 60min.
    Contact then effort/defense (may be same closed bar), subsequent opposing
    delta + close past defense high/low. Expire after 3 bars, log missing/fails.
    No retrospectively eligible early signal. Actual signed notional required.
    """
    f=bars.merge(flow,on='close_ms',how='left',validate='one_to_one');t=f.close_ms.to_numpy();rows=[];states=[];n=60//tf
    for ep,g in contacts.groupby('episode_id',sort=False):
        x=g.iloc[0];i=np.searchsorted(t,int(x.contact_ms));s=-int(x.side);zone=float(x.center);status='NO_EFFORT';eff=None;defense=None
        if i>=len(f) or t[i]!=x.contact_ms:continue
        def log(j,state,**kw):states.append(dict(episode_id=ep,level_id=x.level_id,level_first_known_ms=int(x.level_first_known_ms),available_ms=int(t[j]),state=state,direction=s,**kw))
        log(i,'CONTACT')
        for j in range(i,min(i+4,len(f))):
            if j<n or not f.valid.iloc[j-n:j+1].fillna(False).all():status='MISSING_OR_REJECTED_FLOW';log(j,status);break
            r=f.iloc[j];pre=f.iloc[j-n:j];adverse='sell_quote' if s==1 else 'buy_quote';total=float(r.buy_quote+r.sell_quote);ag=float(r[adverse]);base=float(pre[adverse].median());delta=float(r.delta_quote);ref=float(f.iloc[i-1].close) if i else zone
            extension=max(0.,(ref-f.low.iloc[i:j+1].min())/ref*1e4) if s==1 else max(0.,(f.high.iloc[i:j+1].max()-ref)/ref*1e4)
            ratio=ag/base if base>0 else np.nan;efficiency=extension/(ag/100000) if ag>0 else np.nan
            if eff is None and total>0 and ag/total>=.6 and ratio>=1.5 and x.atr>0 and extension<=.5*x.atr/ref*1e4:
                eff=j;log(j,'EFFORT_LOW_ADVANCE',adverse_quote=ag,adverse_ratio=ratio,adverse_extension_bps=extension,efficiency_bps_per_100k=efficiency,delta_quote=delta);status='NO_DEFENSE'
            if eff is not None and defense is None and (r.close>x.high if s==1 else r.close<x.low):
                defense=j;status='NO_CONFIRMATION';log(j,'DEFENSE',delta_quote=delta)
            if defense is not None and j>defense and s*delta>0 and (r.close>f.high.iloc[defense] if s==1 else r.close<f.low.iloc[defense]):
                log(j,'CONFIRMED',delta_quote=delta);rows.append(dict(episode_id=ep,level_id=x.level_id,level_first_known_ms=int(x.level_first_known_ms),contact_ms=int(t[i]),effort_ms=int(t[eff]),defense_ms=int(t[defense]),feature_available_ms=int(t[j]),signal_ms=int(t[j]),decision_ms=int(t[j]),entry_ms=int(t[j])+v.MIN,direction=s,rule='ABS_A_STRICT',delta_quote=delta));status='CONFIRMED';break
        if status!='CONFIRMED' and status!='MISSING_OR_REJECTED_FLOW':log(min(i+3,len(f)-1),'EXPIRED_'+status)
    return pd.DataFrame(rows),pd.DataFrame(states)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--npz',required=True);p.add_argument('--agg-root',required=True);p.add_argument('--pilot',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--out');p.add_argument('--reconstruct',action='store_true');a=p.parse_args()
    from engine.live.data.quant_features_footprint_v13 import paths,verify,daystr
    lo,hi=v.ms(a.start),v.ms(a.end)
    if lo%DAY or hi%DAY or lo>=hi:raise ValueError('Use whole UTC days')
    archives={};missing=[]
    for d in range(lo,hi,DAY):
        day=daystr(d);x,c=paths(a.agg_root,'BTCUSDT',day)
        if not(x.exists() and c.exists()):missing.append(day);continue
        archives[day]=verify(x,c)
    print(json.dumps(dict(verified=archives,missing=missing),indent=2),flush=True)
    if not a.reconstruct:return
    if missing:raise ValueError('Incomplete archive coverage; no fake flow')
    if not a.out:raise ValueError('Specify new output')
    root=Path(a.pilot);plan=json.loads((root/'plan.json').read_text());tf=int(plan['tf']);b,meta=v.load_npz(a.npz)
    with np.load(a.npz,allow_pickle=False) as z:grid=z['values'];origin=int(z['origin_ms'])
    if lo<origin or hi>origin+len(grid)*v.MIN:raise ValueError('Flow interval outside price grid')
    from engine.live.data.quant_features_orderflow_v151 import reconstruct_compare
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);(out/'plan.json').write_text(json.dumps(dict(price=meta,archives=archives,tf=tf,mode='STRICT',pilot_manifest=v.sha(root/'manifest.json')),indent=2))
    strict,direct,diag,audits=reconstruct_compare(grid,origin,[tf],a.agg_root,'BTCUSDT',archives,lo,hi)
    diag.to_csv(out/'minute_diagnostics.csv.gz',index=False);audits[tf].to_csv(out/'flow_audit.csv.gz',index=False);strict[tf].to_csv(out/'strict_flow.csv.gz',index=False)
    bars=pd.read_csv(root/'bars_native.csv.gz');c=pd.read_csv(root/'contacts.csv.gz');c=c[c.contact_ms.between(lo+tf*v.MIN,hi)];e,states=sequence(c,bars,strict[tf],tf);e.to_csv(out/'abs_signals.csv',index=False);states.to_csv(out/'abs_states.csv.gz',index=False);print('ABS SIGNALS',len(e),'states',len(states),'NOT ECONOMICALLY EVALUATED')
if __name__=='__main__':main()

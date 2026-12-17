"""LUX Micro Order Flow Research V1.1: independent historical experiment.
Native 5m zones, closed 5m/1m stages; matched flow coverage; no orders.
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as sim
from engine.live.data import quant_features_lux_micro_retest_v11 as retest

VERSION="LUX_MICRO_FLOW_RESEARCH_V11"
MIN=v.MIN
DAY=1440*MIN
START="2026-11-15"
SPLIT="2026-11-22"
END="2026-11-30"
HORIZONS=(3,5,10,15,30,60)
BARRIERS=((0.,0.),(.25,.25),(.5,.25),(.5,.5))
FILTERS=("ABS_EFFORT","DELTA_CONTRAST","MOMENTUM")
FIELDS=["buy_quote","sell_quote","delta_quote"]
MIN_PASS=20
MIN_FAIL=20
MIN_DAYS=3
PRE_COVERAGE=.8
STAGES=("CONTACT","DEFENSE","BREAK","SWEEP","RETEST_TOUCH","RETEST_DEFEND","RETEST_CONFIRM","RETEST_SWEEP_RECLAIM")


def verified_csv(root,name,hashes):
    p=Path(root)/name
    if v.sha(p)!=hashes[name]:raise ValueError("Hash mismatch "+str(p))
    return pd.read_csv(p,float_precision="round_trip")


def load_inputs(root,source,lo,hi):
    root=Path(root)
    meta=json.loads((root/"atlas_manifest.json").read_text())
    if meta["version"]!="LUX_MICRO_ATLAS_V1" or meta["symbol"]!="BTCUSDT" or meta["market"]!="BINANCE_USDM":
        raise ValueError("Unexpected atlas")
    b,price_meta=a.load_price(root)
    if price_meta["sha256"]!=meta["hashes"]["bars_1m.csv.gz"]:raise ValueError("Price parent changed")
    b5,c,s,r=[verified_csv(root,n,meta["hashes"]) for n in ("bars_5m.csv.gz","contacts.csv.gz","signals.csv.gz","retests.csv.gz")]
    if source=="prior":
        f=verified_csv(root,"prior_flow5.csv.gz",meta["hashes"])
        step=5
        if not np.array_equal(f.close_ms.to_numpy(),np.arange(lo+5*MIN,hi+5*MIN,5*MIN)):
            raise ValueError("Prior flow grid must equal the frozen 15-day window")
        daily=[]
        for day in range(lo,hi,DAY):
            x=f[f.close_ms.between(day+5*MIN,day+DAY)]
            daily.append(dict(day=v.utc(day)[:10],source="V151_STRICT",required=288,valid=int(x.valid.sum()),resolution=5))
        provenance=[dict(source="prior_flow5.csv.gz",sha256=meta["hashes"]["prior_flow5.csv.gz"])]
    else:
        frames=[];daily=[];provenance=[];missing=[]
        for day in range(lo,hi,DAY):
            ds=pd.Timestamp(day,unit="ms",tz="UTC").strftime("%Y-%m-%d")
            base=root/"agg_days"/ds;mp=base/"manifest.json"
            if not mp.exists():missing.append(ds);continue
            m=json.loads(mp.read_text())
            if m["version"]!="MICRO_AGG_LOCAL_STRICT_V1" or m["date"]!=ds or m["price_sha256"]!=price_meta["sha256"]:
                raise ValueError("Unexpected flow manifest: "+ds)
            x=verified_csv(base,"flow1.csv.gz",m["hashes"])
            if not np.array_equal(x.close_ms,np.arange(day+MIN,day+DAY+MIN,MIN)) or int(x.valid.sum())!=m["valid_minutes"]:
                raise ValueError("Minute grid/count mismatch "+ds)
            if not x.valid.eq(True).equals(x.quality.eq("MATCH_LOCAL_STRICT")):raise ValueError("Audit status mismatch "+ds)
            frames.append(x[["close_ms","valid",*FIELDS]])
            daily.append(dict(day=ds,source="LOCAL_STRICT",required=1440,valid=int(x.valid.sum()),resolution=1))
            provenance.append(dict(date=ds,archive_sha256=m["archive_sha256"],flow_sha256=m["hashes"]["flow1.csv.gz"],manifest_sha256=v.sha(mp)))
        if missing:raise ValueError("Process missing days first: "+", ".join(missing))
        f=pd.concat(frames,ignore_index=True);step=1
    return b,b5,c,s,r,f,step,pd.DataFrame(daily),dict(atlas_sha256=v.sha(root/"atlas_manifest.json"),price_sha256=price_meta["sha256"],flow=provenance)


def flow_grid(b,f,res):
    """Full price clock, but missing/rejected flow remains missing."""
    if not pd.api.types.is_bool_dtype(f.valid):raise ValueError("Flow valid flag not Boolean")
    z=f[["close_ms","valid",*FIELDS]].copy()
    if z.close_ms.duplicated().any() or not z.close_ms.is_monotonic_increasing or (z.close_ms%(res*MIN)).any():
        raise ValueError("Invalid flow timestamps")
    vals=z.loc[z.valid,FIELDS].to_numpy(dtype=float)
    if (not np.isfinite(vals).all() or (vals[:,:2]<0).any() or
        not np.allclose(vals[:,0]-vals[:,1],vals[:,2],rtol=1e-7,atol=.01)):
        raise ValueError("Invalid valid-flow notional")
    p=b[["close_ms","open","high","low","close","quote_volume"]].copy()
    if not np.array_equal(np.diff(p.close_ms),np.full(len(p)-1,res*MIN)):
        raise ValueError("Price grid has gaps")
    if not z.close_ms.isin(p.close_ms).all():raise ValueError("Flow outside price grid")
    p=p.merge(z,on="close_ms",how="left",validate="one_to_one")
    p["valid"]=p.valid.eq(True)
    if res==1 and not np.allclose((p.buy_quote+p.sell_quote)[p.valid],p.quote_volume[p.valid],rtol=1e-8,atol=1e-6):
        raise ValueError("Local strict valid volume mismatch")
    p.loc[~p.valid,FIELDS]=np.nan
    return p


def features(p,res,window):
    """Trailing complete window; baseline = disjoint same-width intervals
    strictly preceding the evaluation window, fixed 60-min lookback.
    At least ceil(80% of prior intervals) must be valid; no zero fill.
    ATR14 uses disjoint price intervals strictly preceding that window.
    """
    k=window//res
    if window%res or window not in (1,3,5) or 60%window:raise ValueError("Invalid feature window")
    n=60//window
    required=math.ceil(n*PRE_COVERAGE)
    out=pd.DataFrame({"decision_ms":p.close_ms})
    for field in FIELDS:
        out[field]=p[field].rolling(k,min_periods=k).sum()
    out["total_quote"]=out.buy_quote+out.sell_quote
    out["flow_valid"]=out.total_quote.notna() & (out.total_quote>0)
    # Same valid interval set for all pre medians since all three flow fields are null together.
    for side in ("buy_quote","sell_quote"):
        hist=pd.concat([out[side].shift(j*k) for j in range(1,n+1)],axis=1)
        cnt=hist.notna().sum(axis=1)
        base=hist.median(axis=1,skipna=True)
        out[side+"_ratio"]=out[side]/base.where((cnt>=required)&(base>0))
    out["baseline_count"]=cnt
    out["baseline_required"]=required
    out["baseline_total"]=n
    out["buy_share"]=out.buy_quote/out.total_quote.where(out.total_quote>0)
    out["sell_share"]=out.sell_quote/out.total_quote.where(out.total_quote>0)
    out["delta_share"]=out.delta_quote/out.total_quote.where(out.total_quote>0)
    prev=p.close.shift(k)
    high=p.high.rolling(k,min_periods=k).max()
    low=p.low.rolling(k,min_periods=k).min()
    tr=pd.concat([high-low,(high-prev).abs(),(low-prev).abs()],axis=1).max(axis=1,skipna=False)
    atr=pd.concat([tr.shift(j*k) for j in range(1,15)],axis=1).mean(axis=1,skipna=False)
    out["move_atr"]=(p.close-prev)/atr.where(atr>0)
    out["move_bps"]=(p.close/prev-1)*1e4
    out["price_close"]=p.close
    out["efficiency_bps_per_million"]=out.move_bps.abs()/(out.total_quote.where(out.total_quote>0)/1e6)
    out["eligible"]=out.flow_valid & out.buy_quote_ratio.notna() & out.sell_quote_ratio.notna() & out.move_atr.notna()
    out["full_pre"]=out.eligible & (cnt==n)
    return out


def structure(c,s,r,b,lo,hi,with_one_minute):
    """Only stages known by their own decision timestamps; no future-derived labels.
    Dedup each stage/direction/decision, choosing by frozen id (never PnL/flow).
    """
    cols=["level_id","level_first_known_ms","center","low","high","family","episode_id"]
    out=[]
    for family,mask in (("CONTACT",np.ones(len(c),bool)),("DEFENSE",c.defense),("BREAK",c.breakout),("SWEEP",c.sweep)):
        q=c[mask].sort_values(["contact_ms","level_id"]).drop_duplicates("episode_id",keep="first").copy()
        q["stage"]=family;q["trigger_tf"]=5;q["decision_ms"]=q.contact_ms
        # CONTACT / DEFENSE / SWEEP = fade side; BREAK = continuation.
        q["direction"]=q.side if family=="BREAK" else -q.side
        q["root_id"]=q.episode_id
        out.append(q[cols+["stage","trigger_tf","decision_ms","direction","root_id"]])
    if with_one_minute:
        roots=s[s.rule.eq("ALL_BREAK") & s.signal_ms.between(lo-60*MIN,hi)].assign(period="ALL")
        x,_=retest.scan(roots,b,1)
        r=pd.concat([r,x[~x.rule.eq("BREAK")]],ignore_index=True) if len(x) else r
    for rule in ("TOUCH","DEFEND","CONFIRM","SWEEP_RECLAIM"):
        q=r[r.rule.eq(rule)].copy()
        q["stage"]="RETEST_"+rule
        if not (q.level_first_known_ms<q.break_ms).all() or not (q.break_ms<q.decision_ms).all():
            raise ValueError("Invalid retest causality")
        out.append(q[cols+["stage","trigger_tf","decision_ms","direction","root_id"]])
    e=pd.concat(out,ignore_index=True)
    e=e[e.decision_ms.between(lo,hi-1)].copy()
    if not (e.level_first_known_ms<e.decision_ms).all() or not e.direction.isin([-1,1]).all():
        raise ValueError("Noncausal event")
    e=e.sort_values(["decision_ms","stage","trigger_tf","direction","root_id","level_id"]).drop_duplicates(["decision_ms","stage","trigger_tf","direction"],keep="first")
    e["event_id"]=[f"{t}:{tf}:{d}:{st}:{root}" for t,tf,d,st,root in zip(e.decision_ms,e.trigger_tf,e.direction,e.stage,e.root_id)]
    e["entry_ms"]=e.decision_ms+MIN
    return e.reset_index(drop=True)


def label(e,f,window):
    q=e.merge(f,on="decision_ms",how="left",validate="many_to_one")
    for k in ("eligible","full_pre","flow_valid"):q[k]=q[k].eq(True)
    long=q.direction.eq(1)
    q["adverse_share"]=np.where(long,q.sell_share,q.buy_share)
    q["adverse_ratio"]=np.where(long,q.sell_quote_ratio,q.buy_quote_ratio)
    q["aligned_share"]=np.where(long,q.buy_share,q.sell_share)
    q["aligned_ratio"]=np.where(long,q.buy_quote_ratio,q.sell_quote_ratio)
    q["signed_move_atr"]=q.move_atr*q.direction
    # Same-time price stages. "ABS" means effort/low net displacement proxy,
    # not passive-order-book absorption or a new executable signal.
    q["ABS_EFFORT"]=q.eligible & (q.adverse_share>=.60)&(q.adverse_ratio>=1.5)&(q.signed_move_atr.abs()<=.35)
    q["DELTA_CONTRAST"]=q.eligible & (q.adverse_share>=.60)&(q.adverse_ratio>=1.5)&(q.signed_move_atr>=0)
    q["MOMENTUM"]=q.eligible & (q.aligned_share>=.60)&(q.aligned_ratio>=1.5)&(q.signed_move_atr>=.5)
    q["window"]=window
    return q


def profile_summary(ret,entry,exit_ms,amb,mask):
    """Unconstrained opportunity mean + independent one-slot simulation.
    Exit at closed-bar timestamp; cooldown = occupied position only.
    """
    loc=np.flatnonzero(mask)
    if not len(loc):return dict(n=0,mean=np.nan,wr=np.nan,executed=0,portfolio=np.nan,dd=np.nan,pf=np.nan,days=0,ambiguities=0)
    r=ret[loc];ix=sim.choose(entry[loc],exit_ms[loc]);rr=r[ix]
    eq=np.r_[1.,np.cumprod(1+rr/100)]
    pnl=np.diff(eq);gain=pnl[pnl>0].sum();loss=-pnl[pnl<0].sum()
    return dict(n=len(loc),mean=float(r.mean()),wr=float((r>0).mean()*100),
        executed=len(ix),portfolio=float((eq[-1]-1)*100),dd=float((eq/np.maximum.accumulate(eq)-1).min()*100),
        pf=float(gain/loss) if loss>0 else np.nan,days=len(np.unique(entry[loc]//DAY)),
        ambiguities=int(amb[loc][ix].sum()))


def compare(ret,entry,exit_ms,amb,pm,eligible,passed):
    matched=pm&eligible;yes=matched&passed;no=matched&~passed
    vals={}
    for group,mask in (("price",pm),("matched",matched),("pass",yes),("fail",no)):
        z=profile_summary(ret,entry,exit_ms,amb,mask)
        vals.update({group+"_"+k:x for k,x in z.items()})
    vals["uplift_pp"]=vals["pass_mean"]-vals["matched_mean"]
    vals["contrast_pp"]=vals["pass_mean"]-vals["fail_mean"]
    # Equal-weight within-day contrast, descriptive only; avoids domination by a busy day.
    # Compute only on dates containing both groups, no implicit zero on missing dates.
    days=entry//DAY
    shared=np.intersect1d(days[yes],days[no])
    diff=[]
    for day in shared:
        diff.append(float(ret[yes&(days==day)].mean()-ret[no&(days==day)].mean()))
    vals["paired_days"]=len(diff)
    vals["paired_day_contrast_pp"]=float(np.mean(diff)) if diff else np.nan
    vals["paired_day_positive"]=int(np.sum(np.array(diff)>0))
    vals["enough_sample"]=vals["pass_n"]>=MIN_PASS and vals["fail_n"]>=MIN_FAIL and vals["pass_days"]>=MIN_DAYS and vals["fail_days"]>=MIN_DAYS
    return vals


def evaluate(b,e,start,split,end):
    """Use common 60m post path for all tested horizons, purged across split."""
    lim=np.where(e.decision_ms<split,split,end)
    valid=(e.entry_ms+max(HORIZONS)*MIN<=lim)
    e=e.assign(period=np.where(e.decision_ms<split,"DEV","CHECK"),post_evaluable=valid)
    rows=[];detail=[]
    for (stage,tf,direction,window),g0 in e[e.post_evaluable].groupby(["stage","trigger_tf","direction","window"],sort=True):
        g=g0.sort_values(["entry_ms","event_id"]).reset_index(drop=True)
        path=sim.path_arrays(b,g,max(HORIZONS))
        d=g.direction.to_numpy();entry=g.entry_ms.to_numpy()
        periods=[("DEV",g.period.eq("DEV").to_numpy()),("CHECK",g.period.eq("CHECK").to_numpy()),("ALL_PURGED",np.ones(len(g),bool))]
        elig=g.eligible.to_numpy();passes={name:g[name].to_numpy() for name in FILTERS}
        for h in HORIZONS:
            for tp,sl in BARRIERS:
                pe,px,mins,reason,amb,mfe,mae=sim.outcomes(path,d,tp,sl,h)
                exit_ms=entry+mins*MIN
                for cost,(fee,slip) in sim.COSTS.items():
                    ret=sim.net_pct(pe,px,d,fee,slip)
                    for period,pm in periods:
                        if not pm.any():continue
                        for name in FILTERS:
                            rows.append(dict(stage=stage,trigger_tf=int(tf),direction=int(direction),window=int(window),
                                horizon=h,tp=tp,sl=sl,cost=cost,period=period,filter=name,
                                **compare(ret,entry,exit_ms,amb,pm,elig,passes[name])))
                    if h==15 and tp==sl==0:
                        q=g[["event_id","window"]].copy()
                        q["cost"]=cost;q["entry_price"]=pe;q["exit_price"]=px;q["exit_ms"]=exit_ms
                        q["net_pct"]=ret;q["mfe_pct"]=mfe;q["mae_pct"]=mae
                        detail.append(q)
    return pd.DataFrame(rows),e,pd.concat(detail,ignore_index=True) if detail else pd.DataFrame()


def ranking(matrix):
    # CHECK results are joined only AFTER ordering by discovery. No pooled- or check-optimized ranking.
    keys=["stage","trigger_tf","direction","window","horizon","tp","sl","filter"]
    x=matrix[(matrix.period=="DEV")&(matrix.cost=="stress")].copy()
    x=x.sort_values(["enough_sample","contrast_pp","pass_n"],ascending=False,na_position="last")
    x["dev_rank"]=np.arange(1,len(x)+1)
    y=matrix[(matrix.period=="CHECK")&(matrix.cost=="stress")][keys+["pass_n","fail_n","pass_mean","contrast_pp","enough_sample"]].rename(columns={k:"check_"+k for k in ["pass_n","fail_n","pass_mean","contrast_pp","enough_sample"]})
    return x.merge(y,on=keys,how="left",sort=False,validate="one_to_one")


def run(root,source):
    lo,split,hi=map(v.ms,(START,SPLIT,END))
    b,b5,c,s,r,f,res,daily,parents=load_inputs(root,source,lo,hi)
    price=b if res==1 else b5
    # 120 min price warmup exceeds the maximum prior ATR and 60m flow baseline.
    p=flow_grid(price[price.close_ms.between(lo-120*MIN,hi)].reset_index(drop=True),f,res)
    ev=structure(c,s,r,b,lo,hi,res==1)
    print("MICRO FLOW STRUCTURE",source,len(ev),"stage events",flush=True)
    labeled=[]
    for w in ((1,3,5) if res==1 else (5,)):
        labeled.append(label(ev,features(p,res,w),w))
    labels=pd.concat(labeled,ignore_index=True)
    matrix,events,detail=evaluate(b,labels,lo,split,hi)
    if matrix.empty:raise ValueError("No evaluable events")
    out=Path(root)/"research_v11"/source;out.mkdir(parents=True,exist_ok=True)
    # Publish in separate run dir so dashboard cannot see a half-written report.
    import tempfile,os
    with tempfile.TemporaryDirectory(prefix=".build-",dir=out) as tmp:
        tmp=Path(tmp)
        files={"matrix.csv.gz":matrix,"events.csv.gz":events,"baseline_outcomes.csv.gz":detail,"ranking.csv.gz":ranking(matrix)}
        for n,frame in files.items():a.atomic_csv(frame,tmp/n)
        daily.to_csv(tmp/"coverage.csv",index=False)
        manifest=dict(version=VERSION,status="EXPLORATORY_NOT_BLIND",source=source,start=START,split=SPLIT,end_exclusive=END,
           structure_events=len(ev),event_window_rows=len(labels),evaluable_rows=int(events.post_evaluable.sum()),matrix_rows=len(matrix),
           flow_resolution_min=res,costs=sim.COSTS,parents=parents,baseline_min_coverage=PRE_COVERAGE,
           horizons=list(HORIZONS),barriers=[list(x) for x in BARRIERS],min_pass=MIN_PASS,min_fail=MIN_FAIL,min_days=MIN_DAYS,
           hashes={n:v.sha(tmp/n) for n in [*files,"coverage.csv"]})
        # Immutable report folder identified by actual output hashes.
        import hashlib
        run_id=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()[:16]
        target=out/run_id
        if not target.exists():
            target.mkdir(exist_ok=False)
            for n in manifest["hashes"]:os.replace(tmp/n,target/n)
            a.atomic_json(manifest,target/"manifest.json")
        elif not (target/"manifest.json").exists() or any(v.sha(target/n)!=h for n,h in manifest["hashes"].items()):
            raise ValueError("Existing run incomplete or corrupted")
        a.atomic_json({"run":run_id},out/"latest.json")
    print("MICRO FLOW COMPLETE",source,len(matrix),"matrix rows",str(target),flush=True)
    return manifest,target


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=a.ROOT)
    parser.add_argument("--source",choices=["prior","local"],default="local")
    args=parser.parse_args()
    run(args.root,args.source)

if __name__=="__main__":main()

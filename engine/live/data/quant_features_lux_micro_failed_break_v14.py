"""Frozen D-LONG (V1.3) Failed Break Recovery. No orders or downloads.
November replay + December chronological validation. Time exits 30/45m only.
"""
import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_v1_matrix as sim
from engine.live.data import quant_features_lux_micro_sequential_v13 as seq

VERSION="LUX_MICRO_FAILED_BREAK_V14"
MIN=v.MIN; DAY=1440*MIN
NOV_START="2026-11-15"; NOV_SPLIT="2026-11-22"; NOV_END="2026-11-30"
DEC_START="2026-12-01"; DEC_END="2026-12-12"
HORIZONS=(30,45)
COMMON_POST=240  # exact same common purge as previously disclosed 45m exploration
RULE="D_FAILED_BREAK"; DIRECTION=1
COHORTS=("price_all","matched","flow","flow_fail")
FIELDS=list(seq.FIELDS)
PLAN=dict(rule=RULE,direction=DIRECTION,range_minutes=15,impulse_share=.60,impulse_ratio=1.5,
          confirm_share=.55,baseline_minutes=60,baseline_valid=48,complete_setup_min=7,
          setup_before_confirmation_min=6,entry_delay_min=1,pulse=0,requires_lux=False,
          horizons=list(HORIZONS),primary_horizon=45,common_post_min=COMMON_POST,
          min_pass=30,min_fail=30,min_days_each=5,barriers="TIME_ONLY",costs=sim.COSTS,
          slots=1,leverage=1,comparison="No parameter tuning in December; primary 45m chosen retrospectively in November.")

def verify_atlas(root):
    root=Path(root)
    p,meta=a.load_price(root);at=json.loads((root/"atlas_manifest.json").read_text())
    if at["version"]!="LUX_MICRO_ATLAS_V1" or at["symbol"]!="BTCUSDT" or at["market"]!="BINANCE_USDM" or at["hashes"]["bars_1m.csv.gz"]!=meta["sha256"]:raise ValueError("Wrong atlas/price parent")
    return p,dict(atlas_sha256=v.sha(root/"atlas_manifest.json"),price_sha256=meta["sha256"])

def make_price_window(b,minutes,lo,hi):
    """Only use reconciled minute data. Non-reconciled rows stay unavailable."""
    cols=["close_ms","valid",*FIELDS]
    m=minutes[cols].copy()
    expected=np.arange(lo+MIN,hi+MIN,MIN,dtype=np.int64)
    if not np.array_equal(m.close_ms,expected) or not pd.api.types.is_bool_dtype(m.valid):raise ValueError("Invalid minute grid or validity")
    ref=b[b.close_ms.between(lo+MIN,hi)].reset_index(drop=True)
    if not np.array_equal(ref.close_ms,expected):raise ValueError("Candle coverage")
    ok=m.valid
    z=m.loc[ok,FIELDS].to_numpy(float)
    if not np.isfinite(z).all() or (z[:,:2]<0).any() or not np.allclose(z[:,0]-z[:,1],z[:,2],rtol=1e-8,atol=1e-6) or not np.allclose(z[:,0]+z[:,1],ref.loc[ok,"quote_volume"],rtol=1e-8,atol=1e-6):raise ValueError("Minute notional audit")
    if m.loc[~ok,FIELDS].notna().any().any():raise ValueError("Unreconciled flow not masked")
    return ref.merge(m,on="close_ms",validate="one_to_one")

def check_grid(grid,p,lo,hi):
    expected=np.arange(lo,hi,seq.SEC5,dtype=np.int64)
    if not np.array_equal(grid.time_ms,expected) or not grid.close_ms.eq((grid.time_ms//MIN+1)*MIN).all():
        raise ValueError("5s grid clock")
    if not pd.api.types.is_bool_dtype(grid.valid) or not grid.valid.eq(grid.close_ms.map(p.set_index("close_ms").valid)).all():
        raise ValueError("5s validity mismatch")
    vals=grid.loc[grid.valid,FIELDS].to_numpy(float)
    if not np.isfinite(vals).all() or (vals[:,:2]<0).any() or not np.allclose(vals[:,0]-vals[:,1],vals[:,2],rtol=1e-8,atol=1e-6) or grid.loc[~grid.valid,FIELDS].notna().any().any():
        raise ValueError("5s notional integrity")
    summed=grid[grid.valid].groupby("close_ms")[FIELDS].sum()
    expected=p[p.valid].set_index("close_ms")[FIELDS]
    if not summed.index.equals(expected.index) or not np.allclose(summed,expected,rtol=1e-8,atol=1e-6):raise ValueError("5s/1m mismatch")

def frozen_candidates(p):
    """Reuse the exact V1.3 code. The burst features are deliberately
    unavailable, because the frozen variant uses pulse=0. No other rule used."""
    p=p.copy()
    for side in ("buy","sell"):
        for w in seq.PULSES[1:]:
            p[f"{side}_peak_{w}"]=np.nan;p[f"{side}_peak_share_{w}"]=np.nan
    x=seq.candidates(seq.features(p))
    x=x[(x.rule==RULE)&(x.direction==DIRECTION)].copy()
    x=x.sort_values("decision_ms").reset_index(drop=True)
    x["event_id"]=[f"{t}:{RULE}:{DIRECTION}" for t in x.decision_ms]
    # Additional descriptive fields, not filters.
    x["break_depth_bps"]=(x.range_lo-x.prev_close)/x.range_lo*10000
    x["reclaim_bps"]=(x.close-x.range_lo)/x.range_lo*10000
    return x

def reference_dir(root,override=None):
    if override is not None:return Path(override)
    base=Path(root)/"sequential_v13"
    rid=json.loads((base/"latest.json").read_text())["run"]
    if not re.fullmatch(r"[0-9a-f]{16}",rid):raise ValueError("Bad V1.3 run id")
    return base/rid

def load_nov(root,b,parents,override=None):
    r=reference_dir(root,override);m=json.loads((r/"manifest.json").read_text())
    if m["version"]!=seq.VERSION or (m["start"],m["split"],m["end_exclusive"])!=(NOV_START,NOV_SPLIT,NOV_END) or m["parents"]["price_sha256"]!=parents["price_sha256"] or m["parents"]["atlas_sha256"]!=parents["atlas_sha256"] or m["plan"]!=seq.PLAN:
        raise ValueError("Wrong V1.3 reference")
    mins=seq.verified(r,m,"minutes.csv.gz");grid=seq.verified(r,m,"flow5s.csv.gz")
    nov=make_price_window(b,mins,v.ms(NOV_START),v.ms(NOV_END))
    check_grid(grid,nov,v.ms(NOV_START),v.ms(NOV_END))
    ev=frozen_candidates(nov);orig=seq.verified(r,m,"events.csv.gz")
    orig=orig[(orig.rule==RULE)&(orig.direction==DIRECTION)].sort_values("decision_ms").reset_index(drop=True)
    # Prove exact parity, including all price-only opportunities, gates and the timestamps.
    for k in ("event_id","decision_ms","entry_ms","setup_ms","complete_setup","eligible","flow_pass"):
        if not ev[k].equals(orig[k]):raise ValueError("V1.3 D replay mismatch: "+k)
    for k in ("range_lo","prev_close","prev2_close","close","baseline_n","impulse_share","impulse_ratio","confirm_share"):
        if not np.allclose(ev[k],orig[k],rtol=1e-10,atol=1e-8,equal_nan=True):raise ValueError("V1.3 D replay mismatch: "+k)
    ev["period"]=np.where(ev.decision_ms<=v.ms(NOV_SPLIT),"NOV_DEV","NOV_CHECK")
    cov=seq.verified(r,m,"coverage.csv")
    if int(cov.valid.sum())!=int(nov.valid.sum()) or len(cov)!=15:raise ValueError("November coverage mismatch")
    cov["window"]="NOV"
    print("FBR14 NOV PARITY",len(ev),"price cases",int(ev.flow_pass.sum()),"flow before purge",flush=True)
    return ev,nov[["close_ms","valid",*FIELDS]],grid,cov,dict(manifest_sha256=v.sha(r/"manifest.json"),hashes={k:m["hashes"][k] for k in ["minutes.csv.gz","flow5s.csv.gz","events.csv.gz","coverage.csv"]})

def load_dec(root,b,parents):
    root=Path(root);lo,hi=v.ms(DEC_START),v.ms(DEC_END);parts=[];grids=[];cov=[];sources=[]
    required=[v.utc(d)[:10] for d in range(lo,hi,DAY)]
    missing=[d for d in required if not (root/"agg_days"/d/"manifest.json").is_file()]
    if missing:raise ValueError("Faltan días de diciembre: "+", ".join(missing))
    for day,ds in zip(range(lo,hi,DAY),required):
        base=root/"agg_days"/ds;mp=base/"manifest.json";m=json.loads(mp.read_text())
        if m["version"]!="MICRO_AGG_LOCAL_STRICT_V1" or m["date"]!=ds or m["price_sha256"]!=parents["price_sha256"]:raise ValueError("Wrong daily parent "+ds)
        f=seq.verified(base,m,"flow1.csv.gz");c=seq.verified(base,m,"cells.csv.gz")
        if not pd.api.types.is_bool_dtype(f.valid) or not f.valid.eq(f.quality.eq("MATCH_LOCAL_STRICT")).all() or int(f.valid.sum())!=m["valid_minutes"]:raise ValueError("Bad daily audit "+ds)
        dayprice=make_price_window(b,f,day,day+DAY)
        ok=f.valid
        for k in ("open","high","low","close","volume","quote_volume"):
            if not np.allclose(f.loc[ok,k],dayprice.loc[ok,k],rtol=1e-8 if k in ("volume","quote_volume") else 0,atol=1e-6 if k in ("volume","quote_volume") else 1e-7):
                raise ValueError("Daily OHLCV mismatch "+ds+" "+k)
        g=seq.cells5_grid(c,f,day,day+DAY)
        check_grid(g,dayprice,day,day+DAY)
        parts.append(dayprice);grids.append(g)
        cov.append(dict(day=ds,window="DEC",required=1440,valid=int(ok.sum()),valid_5m=m["valid_5m"],records=m["records"]))
        sources.append(dict(day=ds,manifest_sha256=v.sha(mp),archive_sha256=m["archive_sha256"],hashes={k:m["hashes"][k] for k in ["flow1.csv.gz","cells.csv.gz"]}))
        print("FBR14 DEC",ds,int(ok.sum()),"/1440",flush=True)
    p=pd.concat(parts,ignore_index=True);grid=pd.concat(grids,ignore_index=True)
    ev=frozen_candidates(p);ev["period"]="DEC_HOLDOUT"
    return ev,p[["close_ms","valid",*FIELDS]],grid,pd.DataFrame(cov),sources

BOUNDS={"NOV_DEV":(NOV_START,NOV_SPLIT),"NOV_CHECK":(NOV_SPLIT,NOV_END),"NOV_ALL":(NOV_START,NOV_END),"DEC_HOLDOUT":(DEC_START,DEC_END)}
REFERENCES={"price_all":"price_all","matched":"matched","flow":"flow_fail","flow_fail":"flow"}
def apply_purge(e):
    e=e.copy()
    lim=e.period.map({k:v.ms(end) for k,(_,end) in BOUNDS.items()})
    if lim.isna().any():raise ValueError("Unknown period")
    e["post_evaluable"]=e.entry_ms+COMMON_POST*MIN<=lim
    return e

def cohort_masks(e):
    eligible=e.eligible.to_numpy(bool);passed=e.flow_pass.to_numpy(bool)
    if (passed&~eligible).any():raise ValueError("Flow pass with no eligibility")
    return dict(price_all=np.ones(len(e),bool),matched=eligible,flow=passed,flow_fail=eligible&~passed)

def day_numbers(e):
    return ((e.decision_ms.to_numpy()-1)//DAY).astype(np.int64)

def sample_and_book(g,net,mask,h,period,entry,exitp):
    """Returns per 1x opportunity plus separately executed one-slot book."""
    idx=np.flatnonzero(mask);r=net[idx];ts=g.entry_ms.to_numpy()[idx]
    days=day_numbers(g)[idx]
    lo,hi=map(v.ms,BOUNDS[period]);duration=(hi-lo)/MIN
    if not len(idx):
        return dict(n=0,days=0,mean_bps=np.nan,median_bps=np.nan,op_win_pct=np.nan,days_positive=0,
            daily_equal_mean_bps=np.nan,no_best_day_mean_bps=np.nan,executed=0,portfolio_pct=np.nan,dd_pct=np.nan,pf=np.nan,exec_win_pct=np.nan,exposure_pct=0.),np.array([],dtype=int),pd.DataFrame()
    chosen=sim.choose(ts,ts+h*MIN);book=sim.metrics(r/100,chosen,np.full(len(idx),h),np.zeros(len(idx),bool),ts,duration)
    daily=pd.DataFrame(dict(day=days,net=r)).groupby("day").net.agg(["mean","sum","size"])
    # Prespecified leave-best-sum-day-out sensitivity, not a new filter.
    best=daily["sum"].idxmax();other=r[days!=best]
    jj=idx[chosen];q=g.iloc[jj][["event_id","decision_ms","entry_ms"]].copy()
    q["entry_price"]=entry[jj];q["exit_price"]=exitp[jj];q["exit_ms"]=q.entry_ms+h*MIN;q["net_bps"]=net[jj]
    q["equity"]=1000*np.cumprod(1+net[jj]/10000)
    q["dd_pct"]=(q.equity.to_numpy()/np.maximum.accumulate(np.r_[1000.,q.equity.to_numpy()])[1:]-1)*100
    return dict(n=len(idx),days=len(daily),mean_bps=float(r.mean()),median_bps=float(np.median(r)),
        op_win_pct=float((r>0).mean()*100),days_positive=int((daily["mean"]>0).sum()),daily_equal_mean_bps=float(daily["mean"].mean()),
        no_best_day_mean_bps=float(other.mean()) if len(other) else np.nan,executed=len(jj),portfolio_pct=book["return_pct"],
        dd_pct=book["book_dd_pct"],pf=book["pf_cash"],exec_win_pct=book["win_rate_pct"],exposure_pct=book["exposure_pct"]),jj,q

def evaluate(b,e,include_dec=None):
    e=apply_purge(e)
    g=e[e.post_evaluable].sort_values("entry_ms").reset_index(drop=True)
    if g.empty:raise ValueError("No evaluable events")
    p=sim.path_arrays(b,g,max(HORIZONS));d=np.ones(len(g),int)
    masks=cohort_masks(g)
    if include_dec is None:include_dec=bool((e.period=="DEC_HOLDOUT").any())
    periods=["NOV_DEV","NOV_CHECK","NOV_ALL"]+(["DEC_HOLDOUT"] if include_dec else [])
    rows=[];op=[];books=[];days_list=[]
    day=day_numbers(g)
    for h in HORIZONS:
        en,ex,_,_,_,mfe,mae=sim.outcomes(p,d,0.,0.,h)
        for cost,fees in sim.COSTS.items():
            net=sim.net_pct(en,ex,d,*fees)*100
            x=g[["event_id","period","decision_ms","entry_ms","eligible","flow_pass"]].copy()
            x["horizon"]=h;x["cost"]=cost;x["entry_price"]=en;x["exit_price"]=ex;x["exit_ms"]=x.entry_ms+h*MIN
            x["net_bps"]=net;x["gross_bps"]=(ex/en-1)*10000;x["mfe_bps"]=mfe*100;x["mae_bps"]=mae*100;op.append(x)
            for period in periods:
                pm=g.period.str.startswith("NOV").to_numpy() if period=="NOV_ALL" else g.period.eq(period).to_numpy()
                stats={};bs={}
                for cohort,mask in masks.items():
                    z,j,q=sample_and_book(g,net,pm&mask,h,period,en,ex);stats[cohort]=z;bs[cohort]=j
                    if len(q):books.append(q.assign(period=period,horizon=h,cost=cost,cohort=cohort))
                    for dy in np.unique(day[pm&mask]):
                        mm=pm&mask&(day==dy);rr=net[mm]
                        days_list.append(dict(period=period,horizon=h,cost=cost,cohort=cohort,day=v.utc(int(dy)*DAY)[:10],n=int(mm.sum()),mean_bps=rr.mean()))
                for cohort,z in stats.items():
                    r=stats[REFERENCES[cohort]];aa=pm&masks[cohort];bb=pm&masks[REFERENCES[cohort]]
                    shared=np.intersect1d(day[aa],day[bb])
                    contrasts=[net[aa&(day==dy)].mean()-net[bb&(day==dy)].mean() for dy in shared]
                    rows.append(dict(period=period,horizon=h,cost=cost,cohort=cohort,**z,
                        reference=REFERENCES[cohort],reference_n=r["n"],reference_mean_bps=r["mean_bps"],
                        uplift_bps=z["mean_bps"]-r["mean_bps"],paired_days=len(shared),
                        paired_positive_days=int(np.sum(np.array(contrasts)>0)),paired_uplift_bps=float(np.mean(contrasts)) if contrasts else np.nan,
                        enough=z["n"]>=30 and r["n"]>=30 and z["days"]>=5 and r["days"]>=5))
    return (pd.DataFrame(rows),e,pd.concat(op,ignore_index=True),
        pd.concat(books,ignore_index=True) if books else pd.DataFrame(),pd.DataFrame(days_list))

def assess(matrix):
    """No promotion gate; minimum sample + descriptive evidence, fixed before Dec.
    Holdout can be encouraging, not validated deployment. November stress must be reported."""
    rows=[]
    for h in HORIZONS:
        x=matrix[(matrix.horizon==h)&(matrix.cohort=="flow")].set_index(["period","cost"])
        if ("DEC_HOLDOUT","base") not in x.index:continue
        b=x.loc[("DEC_HOLDOUT","base")];s=x.loc[("DEC_HOLDOUT","stress")]
        enough=bool(b.enough and s.enough)
        base_ok=bool(b.mean_bps>0 and b.portfolio_pct>0 and b.uplift_bps>0)
        stress_ok=bool(s.mean_bps>0 and s.portfolio_pct>0 and s.uplift_bps>0)
        nov_stress_ok=all(x.loc[(p,"stress")].mean_bps>0 and x.loc[(p,"stress")].portfolio_pct>0 for p in ("NOV_DEV","NOV_CHECK"))
        status="INSUFFICIENT" if not enough else "NOT_POSITIVE_BASE" if not base_ok else "BASE_ONLY" if not stress_ok else "DEC_STRESS_POSITIVE_NOV_NOT" if not nov_stress_ok else "PROMISING_REQUIRES_NEW_TEST"
        rows.append(dict(horizon=h,status=status,enough=enough,base_ok=base_ok,stress_ok=stress_ok,nov_stress_ok=bool(nov_stress_ok)))
    return rows

def run(root,nov_only=False,reference=None):
    root=Path(root);b,parents=verify_atlas(root)
    ev,mins,grid,cov,ref=load_nov(root,b,parents,reference);parents["nov_reference"]=ref
    if not nov_only:
        d,dm,dg,dc,dp=load_dec(root,b,parents)
        ev=pd.concat([ev,d],ignore_index=True);mins=pd.concat([mins,dm],ignore_index=True);grid=pd.concat([grid,dg],ignore_index=True);cov=pd.concat([cov,dc],ignore_index=True)
        parents["dec_days"]=dp
    matrix,events,outcomes,books,days=evaluate(b,ev,include_dec=not nov_only)
    # Confirm exact known reference 45m and 30m replay at common 240m horizon
    # using the validated V1.3 reference source. Keep no hard-coded profit criterion.
    kind="reference" if nov_only else "validation";base=root/"failed_break_v14"/kind;base.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-",dir=base) as tmp:
        tmp=Path(tmp)
        frames={"matrix.csv.gz":matrix,"events.csv.gz":events,"outcomes.csv.gz":outcomes,"ledger.csv.gz":books,
                "daily.csv.gz":days,"minutes.csv.gz":mins,"flow5s.csv.gz":grid}
        for n,f in frames.items():a.atomic_csv(f,tmp/n)
        cov.to_csv(tmp/"coverage.csv",index=False)
        man=dict(version=VERSION,mode=kind,classification="FROZEN_D_CHRONOLOGICAL_CHECK_NOT_BLIND",parents=parents,
            plan=PLAN,seq13_code_sha256=v.sha(Path(seq.__file__)),engine_sha256=v.sha(Path(__file__)),
            windows={k:list(v) for k,v in BOUNDS.items() if kind=="validation" or k!="DEC_HOLDOUT"},
            n_events=len(events),n_evaluable=int(events.post_evaluable.sum()),n_flow=int((events.post_evaluable&events.flow_pass).sum()),
            assessment=assess(matrix),hashes={n:v.sha(tmp/n) for n in [*frames,"coverage.csv"]})
        rid=hashlib.sha256(json.dumps(man,sort_keys=True).encode()).hexdigest()[:16]
        out=base/rid
        if out.exists():
            if not (out/"manifest.json").is_file() or any(v.sha(out/n)!=h for n,h in man["hashes"].items()):raise ValueError("Existing incomplete run")
        else:
            out.mkdir()
            for n in man["hashes"]:os.replace(tmp/n,out/n)
            a.atomic_json(man,out/"manifest.json")
        a.atomic_json(dict(run=rid),base/"latest.json")
    print("FBR14 COMPLETE",kind,len(matrix),out,flush=True)
    return man,out

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=a.ROOT)
    parser.add_argument("--nov-only",action="store_true",help="Replay reference while December is downloading")
    parser.add_argument("--reference",type=Path,help="Override V1.3 result folder, e.g. imported verified ZIP")
    args=parser.parse_args();run(args.root,args.nov_only,args.reference)
if __name__=="__main__":main()

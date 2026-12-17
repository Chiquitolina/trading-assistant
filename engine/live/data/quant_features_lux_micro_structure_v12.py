"""Causal lifecycle and price-only structural quality for the frozen LUX Micro 5m atlas.
A sidecar: does not change Memory, contacts, signals, maps, retest or flow data.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1_matrix as sim

VERSION="LUX_MICRO_STRUCTURE_V12"
STEP=a.STEP
MIN=v.MIN
DIR="structure_v12"
HORIZONS=(15,30,60)
FILES=("intervals.csv.gz","anchors.csv.gz","quality.csv.gz","opportunities.csv.gz","matrix.csv.gz")
# Fixed exploratory bins, never optimized on outcomes.
BINS={
    "formation_min":([0,15,60,240,np.inf],["<15m / único","15–<60m","1–<4h","≥4h"]),
    "age_min":([0,60,240,720,np.inf],["<1h","1–<4h","4–<12h","≥12h"]),
    "continuous_min":([0,60,240,720,np.inf],["<1h","1–<4h","4–<12h","≥12h"]),
    "anchor_count":([1,2,3,4,np.inf],["1","2","3","≥4"]),
    "prior_visits":([0,1,2,4,np.inf],["0","1","2–3","≥4"]),
    "last_rejection_bps":([-np.inf,0,5,15,np.inf],["≤0 / sin rechazo","0–<5","5–<15","≥15"]),
    "max_rejection_bps":([0,10,25,50,np.inf],["<10","10–<25","25–<50","≥50"]),
    "room_pct":([0,.1,.25,.5,np.inf],["<0.10%","0.10–<0.25%","0.25–<0.50%","≥0.50%"]),
}
STAGES=("BREAK","DEFENSE","RETEST_DEFEND")

def verified(root,meta,name):
    p=Path(root)/name
    if v.sha(p)!=meta["hashes"][name]:raise ValueError("Hash mismatch: "+name)
    return pd.read_csv(p,float_precision="round_trip")

def history(b,contacts,maps):
    """Read the full active set, not just nearest six. State at close t can be
    used only after t. For activation at t, quality snapshot is at t-5m.
    Visits are physical band intersections (all active levels), not selected contacts.
    A visit ends on the first non-intersecting bar while active; expiry interrupts it.
    Departure measures close beyond approach-side band edge on that first bar.
    """
    t,o,h,l,c=[b[k].to_numpy() for k in ("close_ms","open","high","low","close")]
    if len(t)<2 or np.any(np.diff(t)!=STEP):raise ValueError("Gapped 5m clock")
    mem=v.Memory(5)
    requested={int(k):g.to_dict("records") for k,g in contacts.groupby("contact_ms")}
    map_rows={int(k):g.to_dict("records") for k,g in maps.groupby("cut_ms")}
    state={};active={};intervals=[];anchors=[];quality=[]
    index={int(x):i for i,x in enumerate(t)}
    def check(row,lv):
        if lv is None:raise ValueError("Original level not active at PRE: "+row["level_id"])
        for k in ("side","first_anchor_ms","level_first_known_ms","family","anchors_at_creation"):
            if row[k]!=lv[k]:raise ValueError("Frozen level mismatch: "+k)
        for k in ("center","low","high"):
            if not np.isclose(row[k],lv[k],rtol=1e-12,atol=1e-10):raise ValueError("Frozen geometry mismatch: "+k)
    def anchor(lv,at,known):
        s=state[lv["level_id"]]
        if s["last_anchor_ms"] is not None and at<=s["last_anchor_ms"]:raise ValueError("Nonmonotonic anchor")
        s["last_anchor_ms"]=at;s["last_anchor_known_ms"]=known;s["anchor_count"]+=1
        j=index[at]
        anchors.append(dict(level_id=lv["level_id"],anchor_ms=at,known_ms=known,price=float(h[j] if lv["side"]==1 else l[j])))
    for i,now_ in enumerate(t):
        now=int(now_)
        pre=now-STEP
        # Contacts and nearest maps must agree with the EXACT frozen PRE state.
        for r in map_rows.get(now,[]):
            check(r,active.get(r["level_id"]))
            if int(r["map_available_ms"])!=pre:raise ValueError("Unexpected PRE snapshot clock")
        for r in requested.get(now,[]):
            lid=r["level_id"];lv=active.get(lid);check(r,lv)
            s=state[lid];age=(pre-lv["level_first_known_ms"])/MIN
            quality.append(dict(level_id=lid,contact_ms=now,quality_ms=pre,family=lv["family"],
                anchor_count=s["anchor_count"],formation_min=(s["last_anchor_ms"]-lv["first_anchor_ms"])/MIN,
                age_min=age,continuous_min=(pre-s["since"])/MIN,active_min=s["active_ms"]/MIN,
                active_share=s["active_ms"]/(age*MIN) if age>0 else np.nan,
                last_anchor_ms=s["last_anchor_ms"],last_anchor_known_ms=s["last_anchor_known_ms"],
                range_windows=sum(x["level_id"]==lid for x in mem.ranges.values()),
                prior_visits=s["visits"],prior_touch_bars=s["touch_bars"],
                visit_open=s["visiting"],prior_rejections=s["rejects"],
                last_rejection_bps=s["last_rejection"],max_rejection_bps=s["max_rejection"],
                history_start_ms=int(t[0]),room_pct=r["room_pct"]))
        # Bar (pre, now] is observed with the map available at pre.
        for lid,lv in active.items():
            s=state[lid];s["active_ms"]+=STEP
            hit=h[i]>=lv["low"] and l[i]<=lv["high"]
            if hit:
                s["touch_bars"]+=1;s["visiting"]=True
            elif s["visiting"]:
                s["visiting"]=False;s["visits"]+=1
                edge=lv["low"] if lv["side"]==1 else lv["high"]
                # Positive departure toward the original approach side; negative through.
                val=float(-lv["side"]*(c[i]/edge-1)*10000)
                s["last_rejection"]=val
                if val>0:
                    s["rejects"]+=1
                    s["max_rejection"]=max(s["max_rejection"],val) if np.isfinite(s["max_rejection"]) else val
        mem.update(i,t,h,l)
        nxt={lv["level_id"]:lv for lv in mem.active()}
        for lid in active.keys()-nxt.keys():
            s=state[lid]
            intervals.append(dict(level_id=lid,start_ms=s["since"],end_ms=now,right_censored=False))
            s["visiting"]=False;s["since"]=None
        for lid in nxt.keys()-active.keys():
            if lid not in state:
                state[lid]=dict(since=None,active_ms=0,anchor_count=0,last_anchor_ms=None,last_anchor_known_ms=None,
                    visits=0,touch_bars=0,visiting=False,rejects=0,last_rejection=np.nan,max_rejection=np.nan)
                lv=nxt[lid]
                anchor(lv,int(lv["first_anchor_ms"]),now)
                if lv["family"]=="PIVOT_CLUSTER":
                    second=int(lid.split(":")[-1]);anchor(lv,second,now)
            state[lid]["since"]=now
        # Refreshes are detectable at exact confirmation; original immutable geometry retained.
        for cs in mem.clusters.values():
            for cl in cs:
                lv=cl["level"];s=state[lv["level_id"]]
                if int(cl["anchor"])>s["last_anchor_ms"]:
                    anchor(lv,int(cl["anchor"]),int(cl["last"]))
        active=nxt
    for lid in active:
        intervals.append(dict(level_id=lid,start_ms=state[lid]["since"],end_ms=int(t[-1]),right_censored=True))
    if sum(map(len,requested.values()))!=len(quality) or not set(map_rows)<=set(index):
        raise ValueError("Missing audit clock")
    q=pd.DataFrame(quality)
    if len(q) and (not (q.last_anchor_known_ms<=q.quality_ms).all() or not (q.active_min<=q.age_min+1e-9).all()):
        raise ValueError("Future anchor or impossible activity")
    # Retain immutable geometry on each interval, so chart can independently check identity.
    iv=pd.DataFrame(intervals).merge(pd.DataFrame(mem.levels.values()),on="level_id",validate="many_to_one")
    return iv.sort_values(["level_id","start_ms"]).reset_index(drop=True),pd.DataFrame(anchors).sort_values(["level_id","known_ms","anchor_ms"]).reset_index(drop=True),q

def opportunity_rows(c,r,q,meta):
    base=[]
    for stage,mask in (("BREAK",c.breakout),("DEFENSE",c.defense)):
        z=c[mask].sort_values(["contact_ms","level_id"]).drop_duplicates("episode_id").copy()
        z=z[["level_id","episode_id","contact_ms","direction","side","center"]]
        z["direction"]=z.side if stage=="BREAK" else -z.side
        z["decision_ms"]=z.contact_ms;z["stage"]=stage;z["root_id"]=z.episode_id
        base.append(z.drop(columns="side"))
    z=r[r.rule.eq("DEFEND")].sort_values(["decision_ms","root_id"]).drop_duplicates("root_id").copy()
    z=z[["level_id","episode_id","break_ms","decision_ms","direction","center","root_id"]].rename(columns={"break_ms":"contact_ms"})
    z["stage"]="RETEST_DEFEND";base.append(z)
    e=pd.concat(base,ignore_index=True).sort_values(["decision_ms","stage","direction","level_id","root_id"])
    e=e.drop_duplicates(["decision_ms","stage","direction"]).merge(q,on=["level_id","contact_ms"],how="left",validate="many_to_one")
    if e.quality_ms.isna().any() or not (e.quality_ms<e.decision_ms).all():raise ValueError("Missing PRE quality")
    # Monthly separate cohorts and common 60m post, purged before all month boundaries.
    # For retest, quality is frozen at PRE breakout, NOT reconstructed from future touches.
    e["period"]=pd.to_datetime(e.decision_ms-1,unit="ms",utc=True).dt.strftime("%Y-%m")
    e["entry_ms"]=e.decision_ms+MIN
    end=v.ms(meta["end_exclusive"])
    upper={p:min(end,v.ms(pd.Timestamp(p)+pd.offsets.MonthBegin(1))) for p in e.period.unique()}
    e["post_evaluable"]=e.entry_ms+max(HORIZONS)*MIN<=e.period.map(upper)
    return e.reset_index(drop=True)

def outcomes(b,e):
    z=e[e.post_evaluable].copy()
    if z.empty:raise ValueError("No evaluable cases")
    p=sim.path_arrays(b,z,max(HORIZONS));d=z.direction.to_numpy()
    for h in HORIZONS:
        en,ex,_,_,_,mfe,mae=sim.outcomes(p,d,0.,0.,h)
        z[f"mfe_{h}_bps"]=mfe*100;z[f"mae_{h}_bps"]=mae*100
        z[f"gross_{h}_bps"]=(ex/en-1)*d*10000
        for cost,fees in sim.COSTS.items():z[f"{cost}_{h}_bps"]=sim.net_pct(en,ex,d,*fees)*100
    return z

def matrix(z):
    """Pooled and within-family marginal descriptions; not ranking/selection."""
    return pd.concat([_matrix(z,'ALL'),*[_matrix(g,str(f)) for f,g in z.groupby("family")]],ignore_index=True)

def _matrix(z,family_scope):
    # Fixed marginal comparisons, no combinations and no filter selection.
    x=z.copy()
    x["family_bin"]=x.family
    for k,(edges,labels) in BINS.items():
        values=x[k].copy()
        if k=="last_rejection_bps":values=values.where(values!=0,-1e-12)
        x[k+"_bin"]=pd.cut(values,bins=edges,labels=labels,right=False).astype("object").fillna("Sin dato")
    x["all_bin"]="Todos"
    fields=["all","family",*BINS]
    rows=[]
    for period in ["ALL_PURGED",*sorted(x.period.unique())]:
        zz=x if period=="ALL_PURGED" else x[x.period.eq(period)]
        for (stage,direction),g0 in zz.groupby(["stage","direction"]):
            for dimension in fields:
                for bucket,g in g0.groupby(dimension+"_bin",sort=False):
                    days=int((g.decision_ms//(1440*MIN)).nunique())
                    for h in HORIZONS:
                        for cost in sim.COSTS:
                            r=g[f"{cost}_{h}_bps"];base=g0[f"{cost}_{h}_bps"]
                            rows.append(dict(family_scope=family_scope,period=period,stage=stage,direction=direction,dimension=dimension,bucket=bucket,
                                horizon=h,cost=cost,n=len(g),baseline_n=len(g0),days=days,
                                mean_bps=r.mean(),median_bps=r.median(),baseline_bps=base.mean(),
                                uplift_bps=r.mean()-base.mean(),positive_pct=100*(r>0).mean(),
                                mfe_bps=g[f"mfe_{h}_bps"].mean(),mae_bps=g[f"mae_{h}_bps"].mean(),
                                enough=len(g)>=30 and days>=5))
    return pd.DataFrame(rows)

def prepare(root):
    root=Path(root);meta=json.loads((root/"atlas_manifest.json").read_text())
    if meta["version"]!="LUX_MICRO_ATLAS_V1" or meta["symbol"]!="BTCUSDT" or meta["market"]!="BINANCE_USDM":raise ValueError("Unexpected atlas")
    parent=v.sha(root/"atlas_manifest.json")
    b,price=a.load_price(root)
    if price["sha256"]!=meta["hashes"]["bars_1m.csv.gz"]:raise ValueError("Price parent changed")
    b5,c,m,r=[verified(root,meta,n) for n in ("bars_5m.csv.gz","contacts.csv.gz","maps.csv.gz","retests.csv.gz")]
    expected=a.v.aggregate(b,5)
    if not np.array_equal(expected.close_ms,b5.close_ms) or not np.allclose(expected[v.COLS[1:]],b5[v.COLS[1:]],rtol=1e-12,atol=1e-8):raise ValueError("5m aggregation mismatch")
    print("STRUCTURE V12 replay",len(b5),"bars; frozen contacts",len(c),flush=True)
    iv,an,q=history(b5,c,m)
    if len(q)!=meta["contacts"] or iv.level_id.nunique()!=meta["levels"]:raise ValueError("Replay count mismatch")
    print("STRUCTURE V12",len(iv),"intervals",len(an),"anchors",len(q),"quality snapshots",flush=True)
    e=opportunity_rows(c,r,q,meta);z=outcomes(b,e);mx=matrix(z)
    e=e.merge(z[["level_id","stage","direction","decision_ms",*[k for k in z.columns if k.endswith("_bps") and k not in e.columns]]],on=["level_id","stage","direction","decision_ms"],how="left",validate="one_to_one")
    out=root/DIR;out.mkdir(exist_ok=True)
    # Only write sidecar; manifest last, readers verify every file hash.
    for n,f in zip(FILES,(iv,an,q,e,mx)):a.atomic_csv(f,out/n)
    man=dict(version=VERSION,atlas_sha256=parent,symbol=meta["symbol"],start=meta["start"],end_exclusive=meta["end_exclusive"],
        levels=int(iv.level_id.nunique()),intervals=len(iv),anchors=len(an),quality_rows=len(q),
        opportunities=len(e),post_evaluable=len(z),matrix_rows=len(mx),costs=sim.COSTS,horizons=HORIZONS,
        detector_sha256=v.sha(Path(v.__file__)),classification="EXPLORATORY_NOT_BLIND",
        hashes={n:v.sha(out/n) for n in FILES})
    a.atomic_json(man,out/"manifest.json")
    print("STRUCTURE V12 COMPLETE",len(z),len(mx),out,flush=True)
    return man

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=a.ROOT);args=p.parse_args();prepare(args.root)
if __name__=="__main__":main()

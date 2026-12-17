"""Frozen experimental BTC order-flow sequences. No live orders, no downloads.
UTC exclusive closes; 5-second cells are aggregates, not a 5-second OHLC path.
"""
import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1_matrix as sim
from engine.live.data import quant_features_lux_micro_structure_v12 as struct

VERSION="LUX_MICRO_SEQUENTIAL_V13"
START="2026-11-15"; SPLIT="2026-11-22"; END="2026-11-30"
MIN=v.MIN; DAY=1440*MIN; SEC5=5000
HORIZONS=(3,5,10,15,30)
BARRIERS=((0.,0.),(.25,.25))
PULSES=(0,5,15,30)  # 0 = minute sequence without extra burst filter
RULES=("A_ABSORPTION","B_CONTINUATION","C_EXHAUSTION","D_FAILED_BREAK")
FIELDS=("buy_quote","sell_quote","delta_quote")
MIN_CASES=30; MIN_DAYS=5
PLAN=dict(baseline_valid=48,baseline_minutes=60,setup_minutes=6,
    impulse_share=.60,impulse_ratio=1.5,confirm_share=.55,
    absorption_abs_atr=.35,continuation_atr=.5,exhaustion_early_atr=.5,
    exhaustion_recent_over_early=.5,exhaustion_quote_ratio=.8,exhaustion_efficiency_ratio=.5,
    pulse_peak_ratio=1.5,pulse_peak_share=.60,range_minutes=15,
    quality_anchors=2,quality_formation_min=60,quality_continuous_min=60,
    entry_delay_min=1,common_post_min=30,baseline_scope="preceding 60 minutes, excludes entire six-minute setup and confirm")

COHORTS=("price_all","matched","horizontal","quality_horizontal","flow","flow_no_horizontal",
         "flow_horizontal","flow_quality","flow_fail","horizontal_flow_fail","quality_flow_fail")

def verified(root,meta,name):
    p=Path(root)/name
    if v.sha(p)!=meta["hashes"][name]:raise ValueError("Hash mismatch "+str(p))
    return pd.read_csv(p,float_precision="round_trip")

def cells5_grid(c, f, lo, hi):
    """Verify day cell identity, validity and quote totals per side on valid minutes.
    Zero only means no trade in a bucket inside an independently reconciled minute.
    Invalid minute buckets remain NaN even if some trades were observed.
    """
    required=["time_ms","close_ms","side","quote","qty","records","max_trade","valid","price_bin","vwap"]
    if not set(required)<=set(c):raise ValueError("Bad cells schema")
    if not pd.api.types.is_bool_dtype(c.valid) or not pd.api.types.is_bool_dtype(f.valid):raise ValueError("Non-Boolean validity")
    if c.duplicated(["time_ms","price_bin","side"]).any() or not c.side.isin(["BUY","SELL"]).all():raise ValueError("Duplicate/unknown cell")
    if not c.time_ms.between(lo,hi-SEC5).all() or (c.time_ms%SEC5).any() or not c.close_ms.eq((c.time_ms//MIN+1)*MIN).all():raise ValueError("Cell clock")
    vals=c[["quote","qty","records","max_trade","vwap"]].to_numpy(float)
    if not np.isfinite(vals).all() or (vals<=0).any() or not np.allclose(c.quote/c.qty,c.vwap,rtol=1e-10) or (c.max_trade>c.quote*(1+1e-10)).any():raise ValueError("Cell values")
    valid=f.set_index("close_ms").valid
    if not c.valid.eq(c.close_ms.map(valid)).all():raise ValueError("Cell minute validity mismatch")
    x=c[c.valid]
    g=x.groupby(["time_ms","side"]).quote.sum().unstack(fill_value=0).reindex(columns=["BUY","SELL"],fill_value=0)
    grid=pd.DataFrame({"time_ms":np.arange(lo,hi,SEC5,dtype=np.int64)})
    grid["close_ms"]=(grid.time_ms//MIN+1)*MIN
    grid=grid.join(g,on="time_ms").rename(columns={"BUY":"buy_quote","SELL":"sell_quote"})
    grid["valid"]=grid.close_ms.map(valid)
    if grid.valid.isna().any():raise ValueError("5s outside minute grid")
    grid[list(FIELDS[:2])]=grid[list(FIELDS[:2])].fillna(0.)
    grid.loc[~grid.valid,list(FIELDS[:2])]=np.nan
    check=grid[grid.valid].groupby("close_ms")[list(FIELDS[:2])].sum()
    target=f[f.valid].set_index("close_ms")[list(FIELDS[:2])]
    if not check.index.equals(target.index) or not np.allclose(check,target,rtol=1e-8,atol=1e-6):raise ValueError("5s notional does not reconcile to minute")
    grid["delta_quote"]=grid.buy_quote-grid.sell_quote
    return grid

def peak_features(grid,seconds):
    """Fixed nonoverlapping UTC-aligned windows within each minute.
    Peak quote per side, share taken in exactly its own peak bucket.
    No OHLC or sequencing within a 5s cell inferred.
    """
    step=seconds*1000; k=seconds//5
    if seconds not in PULSES[1:]:raise ValueError("Bad burst width")
    g=grid.assign(bucket=(grid.time_ms//step)*step).groupby(["close_ms","bucket"],sort=True)
    x=g[list(FIELDS[:2])].sum(min_count=k).reset_index()
    out=pd.DataFrame({"close_ms":grid.close_ms.unique()}).set_index("close_ms")
    for side in ("buy","sell"):
        col=side+"_quote"; y=x[x[col].notna()]
        peak=y.loc[y.groupby("close_ms")[col].idxmax()].set_index("close_ms")
        out[f"{side}_peak_{seconds}"]=peak[col]
        out[f"{side}_peak_share_{seconds}"]=peak[col]/(peak.buy_quote+peak.sell_quote).where(lambda z:z>0)
    return out.reset_index()

def load(root):
    lo,hi=v.ms(START),v.ms(END)
    root=Path(root);meta=json.loads((root/"atlas_manifest.json").read_text());b,price=a.load_price(root)
    if meta["version"]!="LUX_MICRO_ATLAS_V1" or meta["symbol"]!="BTCUSDT" or meta["market"]!="BINANCE_USDM" or meta["hashes"]["bars_1m.csv.gz"]!=price["sha256"]:raise ValueError("Atlas identity or price parent")
    sp=root/struct.DIR; sm=json.loads((sp/"manifest.json").read_text())
    if sm["version"]!=struct.VERSION or sm["atlas_sha256"]!=v.sha(root/"atlas_manifest.json") or sm["detector_sha256"]!=v.sha(Path(v.__file__)):raise ValueError("Run V1.2 structure first, matching atlas/detector")
    iv,an=[verified(sp,sm,n) for n in ("intervals.csv.gz","anchors.csv.gz")]
    frames=[];grids=[];daily=[];parents=[];missing=[]
    for day in range(lo,hi,DAY):
        ds=v.utc(day)[:10];base=root/"agg_days"/ds;mp=base/"manifest.json"
        if not mp.exists():missing.append(ds);continue
        m=json.loads(mp.read_text())
        if m["version"]!="MICRO_AGG_LOCAL_STRICT_V1" or m["date"]!=ds or m["price_sha256"]!=price["sha256"]:raise ValueError("Invalid day parent "+ds)
        f=verified(base,m,"flow1.csv.gz");c=verified(base,m,"cells.csv.gz")
        ref=b[b.close_ms.between(day+MIN,day+DAY)].reset_index(drop=True)
        if not np.array_equal(f.close_ms,np.arange(day+MIN,day+DAY+MIN,MIN)) or not f.valid.eq(f.quality.eq("MATCH_LOCAL_STRICT")).all() or int(f.valid.sum())!=m["valid_minutes"]:raise ValueError("Minute audit "+ds)
        if not np.array_equal(ref.close_ms,f.close_ms):raise ValueError("Price clock "+ds)
        ok=f.valid
        for col in ("open","high","low","close","volume","quote_volume"):
            if not np.allclose(f.loc[ok,col],ref.loc[ok,col],rtol=1e-8 if col in ("volume","quote_volume") else 0,atol=1e-6 if col in ("volume","quote_volume") else 1e-7):raise ValueError("Audit parity "+ds+" "+col)
        val=f.loc[ok,list(FIELDS)].to_numpy(float)
        if not np.isfinite(val).all() or (val[:,:2]<0).any() or not np.allclose(val[:,0]-val[:,1],val[:,2],rtol=1e-8,atol=1e-6) or not np.allclose(val[:,0]+val[:,1],ref.loc[ok,"quote_volume"],rtol=1e-8,atol=1e-6):raise ValueError("Valid flow arithmetic")
        grid=cells5_grid(c,f,day,day+DAY)
        p=ref.merge(f[["close_ms","valid",*FIELDS]],on="close_ms",validate="one_to_one")
        p.loc[~p.valid,list(FIELDS)]=np.nan
        for s in PULSES[1:]:p=p.merge(peak_features(grid,s),on="close_ms",validate="one_to_one")
        frames.append(p);grids.append(grid);daily.append(dict(day=ds,required=1440,valid=int(ok.sum()),valid_5m=m["valid_5m"],records=m["records"]))
        parents.append(dict(day=ds,manifest_sha256=v.sha(mp),archive_sha256=m["archive_sha256"],hashes={k:m["hashes"][k] for k in ["flow1.csv.gz","cells.csv.gz"]}))
        print("SEQ13 FLOW",ds,int(ok.sum()),"/1440",flush=True)
    if missing:raise ValueError("Missing daily manifests: "+", ".join(missing)+"; finish aggTrades reconstruction")
    p=pd.concat(frames,ignore_index=True);grid=pd.concat(grids,ignore_index=True)
    return b,p,grid,iv,an,pd.DataFrame(daily),dict(atlas_sha256=v.sha(root/"atlas_manifest.json"),structure_sha256=v.sha(sp/"manifest.json"),days=parents,price_sha256=price["sha256"])

def features(p):
    """At close t: six setup minutes t-6...t-1, confirmation t.
    Historical baseline and ATR end at t-7, never include setup or confirmation.
    """
    if not np.array_equal(np.diff(p.close_ms),np.full(len(p)-1,MIN)):raise ValueError("Minute clock gap")
    f=p.copy();c=f.close;prev=c.shift(1)
    tr=pd.concat([f.high-f.low,(f.high-prev).abs(),(f.low-prev).abs()],axis=1).max(axis=1,skipna=False)
    f["atr"]=tr.shift(7).rolling(14,min_periods=14).mean().where(lambda x:x>0)
    f["setup_ms"]=f.close_ms-7*MIN
    f["early_start_close"]=c.shift(7)
    f["recent_move"]=c.shift(1)-c.shift(4)
    f["early_move"]=c.shift(4)-c.shift(7)
    f["recent_hi"]=f.high.shift(1).rolling(3,min_periods=3).max()
    f["recent_lo"]=f.low.shift(1).rolling(3,min_periods=3).min()
    f["range_hi"]=f.high.shift(2).rolling(15,min_periods=15).max()
    f["range_lo"]=f.low.shift(2).rolling(15,min_periods=15).min()
    f["complete_setup"]=f.valid.rolling(7,min_periods=7).sum().eq(7)
    f["baseline_n"]=f.valid.shift(7).rolling(60,min_periods=60).sum()
    for side in ("buy","sell"):
        x=f[side+"_quote"]
        med=x.shift(7).rolling(60,min_periods=48).median().where(f.baseline_n>=48).where(lambda z:z>0)
        f[side+"_base"]=med
        f[side+"_recent"]=x.shift(1).rolling(3,min_periods=3).sum()
        f[side+"_early"]=x.shift(4).rolling(3,min_periods=3).sum()
        f[side+"_last"]=x.shift(1)
        for s in PULSES[1:]:
            col=f"{side}_peak_{s}"; m=f[col].shift(7).rolling(60,min_periods=48).median().where(f.baseline_n>=48).where(lambda z:z>0)
            f[f"{side}_peak_ratio_{s}"]=f[col].shift(1)/m
            f[f"{side}_burst_share_{s}"]=f[f"{side}_peak_share_{s}"].shift(1)
    f["prev_close"]=prev;f["prev2_close"]=c.shift(2);f["prev_hi"]=f.high.shift(1);f["prev_lo"]=f.low.shift(1);f["recent_start_close"]=c.shift(4)
    return f

def candidates(f):
    """Common price opportunities per setup. Flow labels are overlays, not a
    look-ahead selector. One setup/direction/decision; no future cooldown selection.
    Flow-only means no LUX condition, not no price confirmation.
    """
    out=[]
    for direction in (1,-1):
        aligned="buy" if direction==1 else "sell";opposed="sell" if direction==1 else "buy"
        confirm=f.close.gt(f.prev_hi) if direction==1 else f.close.lt(f.prev_lo)
        common=f.atr.notna() & f.range_hi.notna() & f.setup_ms.notna()
        price_masks={
            "A_ABSORPTION":confirm&(f.recent_move.abs()<=.35*f.atr),
            "B_CONTINUATION":confirm&(direction*f.recent_move>=.5*f.atr),
            "C_EXHAUSTION":confirm&(-direction*f.early_move>=.5*f.atr)&(-direction*f.recent_move>=0)&(-direction*f.recent_move<=.5*(-direction*f.early_move)),
            "D_FAILED_BREAK":((f.prev2_close>=f.range_lo)&(f.prev_close<f.range_lo)&(f.close>f.range_lo)&(f.close>f.prev_close)) if direction==1 else ((f.prev2_close<=f.range_hi)&(f.prev_close>f.range_hi)&(f.close<f.range_hi)&(f.close<f.prev_close))
        }
        for rule,mask in price_masks.items():
            g=f[common&mask].copy()
            side=aligned if rule=="B_CONTINUATION" else opposed
            other=opposed if side==aligned else aligned
            x=g[side+"_last"] if rule=="D_FAILED_BREAK" else g[side+"_recent"]
            y=g[other+"_last"] if rule=="D_FAILED_BREAK" else g[other+"_recent"]
            n=1 if rule=="D_FAILED_BREAK" else 3
            g["impulse_share"]=x/(x+y).where(lambda z:z>0)
            g["impulse_ratio"]=(x/n)/g[side+"_base"]
            g["confirm_share"]=g[aligned+"_quote"]/(g.buy_quote+g.sell_quote).where(lambda z:z>0)
            g["early_share"]=g[side+"_early"]/(g[side+"_early"]+g[other+"_early"]).where(lambda z:z>0)
            g["early_ratio"]=(g[side+"_early"]/3)/g[side+"_base"]
            g["early_efficiency"]=(g.early_move.abs()/g.early_start_close)*1e4/(g[side+"_early"].where(lambda z:z>0)/1e6)
            g["recent_efficiency"]=(g.recent_move.abs()/g.recent_start_close)*1e4/(g[side+"_recent"].where(lambda z:z>0)/1e6)
            g["efficiency_ratio"]=g.recent_efficiency/g.early_efficiency.where(lambda z:z>0)
            g["eligible"]=g.complete_setup&(g.baseline_n>=48)&g.impulse_share.notna()&g.impulse_ratio.notna()&g.confirm_share.notna()
            if rule=="C_EXHAUSTION":g["eligible"] &= g.early_share.notna()&g.early_ratio.notna()&g.efficiency_ratio.notna()
            g["flow_pass"]=g.eligible&(g.impulse_share>=.60)&(g.impulse_ratio>=1.5)&(g.confirm_share>=.55)
            if rule=="C_EXHAUSTION":
                g["flow_pass"] &= (g.early_share>=.60)&(g.early_ratio>=1.5)&(g[side+"_recent"]>=.8*g[side+"_early"])&(g.efficiency_ratio<=.5)
            for s in PULSES[1:]:
                g[f"burst_ratio_{s}"]=g[f"{side}_peak_ratio_{s}"]
                g[f"burst_share_{s}"]=g[f"{side}_burst_share_{s}"]
            g["rule"]=rule;g["direction"]=direction;g["impulse_side"]=side
            g["decision_ms"]=g.close_ms;g["entry_ms"]=g.decision_ms+MIN
            columns=["rule","direction","impulse_side","decision_ms","entry_ms","setup_ms","open","high","low","close","prev_close","prev2_close","prev_hi","prev_lo","recent_hi","recent_lo","recent_start_close","range_hi","range_lo","atr","recent_move","early_move","baseline_n","complete_setup","eligible","flow_pass","impulse_share","impulse_ratio","confirm_share","early_share","early_ratio","early_efficiency","recent_efficiency","efficiency_ratio",*[f"burst_{k}_{s}" for s in PULSES[1:] for k in ("ratio","share")]]
            out.append(g[columns])
    return pd.concat(out,ignore_index=True).sort_values(["decision_ms","rule","direction"]).reset_index(drop=True)

def attach_structure(e,iv,an):
    """Full V12 active interval set as-of setup start. The same interval must
    cover the precursor (through t-1). No nearest-six omission, future anchors
    or post-decision lifespan. A/C fades, B continuation, D failed LUX break.
    When several fit: nearest to pre-sequence price, not strongest/outcome.
    """
    from bisect import bisect_right
    import heapq
    iv=iv.sort_values(["start_ms","level_id"]).reset_index(drop=True)
    rows=list(iv.itertuples(index=False));j=0;active={};heap=[];res=[]
    anchors={lid:(g.known_ms.to_numpy(),g.anchor_ms.to_numpy()) for lid,g in an.sort_values(["known_ms","anchor_ms"]).groupby("level_id")}
    for r in e.sort_values(["decision_ms","rule","direction"]).itertuples(index=False):
        start=int(r.setup_ms);prec=int(r.decision_ms)-MIN
        while j<len(rows) and rows[j].start_ms<=start:
            z=rows[j];active[j]=z;heapq.heappush(heap,(z.end_ms,j));j+=1
        # Expired interval at setup is not eligible; end == precursor close
        # was still valid during the precursor bar.
        while heap and heap[0][0]<=start:
            _,k=heapq.heappop(heap);active.pop(k,None)
        side=r.direction if r.rule=="B_CONTINUATION" else -r.direction
        matches=[]
        for z in active.values():
            if z.side!=side or z.end_ms<prec:continue
            if r.rule=="B_CONTINUATION":
                match=(r.recent_lo<=z.high and r.recent_hi>=z.low and
                       ((r.recent_start_close<=z.high and r.prev_close>z.high) if side==1 else (r.recent_start_close>=z.low and r.prev_close<z.low)))
            elif r.rule=="D_FAILED_BREAK":
                match=((r.prev2_close>=z.low and r.prev_close<z.low and r.close>z.high) if side==-1 else (r.prev2_close<=z.high and r.prev_close>z.high and r.close<z.low))
            else:
                match=(r.recent_lo<=z.high and r.recent_hi>=z.low and
                    ((r.recent_start_close>=z.low and r.close>z.high) if side==-1 else (r.recent_start_close<=z.high and r.close<z.low)))
            if match:matches.append(z)
        if not matches:
            res.append(dict(level_id="",horizontal=False,quality_horizontal=False,level_center=np.nan,
                level_low=np.nan,level_high=np.nan,level_anchors=np.nan,level_formation_min=np.nan,level_continuous_min=np.nan,level_first_known_ms=np.nan,level_interval_start_ms=np.nan))
            continue
        z=min(matches,key=lambda q:(abs(q.center-r.recent_start_close),q.level_id))
        ks,ats=anchors[z.level_id];n=bisect_right(ks,start)
        if n==0 or z.level_first_known_ms>start:raise ValueError("Noncausal structural anchor")
        span=(int(ats[:n].max())-int(ats[:n].min()))/MIN;duration=(start-z.start_ms)/MIN
        quality=z.family=="PIVOT_CLUSTER" and n>=2 and span>=60 and duration>=60
        res.append(dict(level_id=z.level_id,horizontal=True,quality_horizontal=quality,level_center=z.center,level_low=z.low,level_high=z.high,
            level_anchors=n,level_formation_min=span,level_continuous_min=duration,level_first_known_ms=z.level_first_known_ms,level_interval_start_ms=z.start_ms))
    return pd.concat([e.sort_values(["decision_ms","rule","direction"]).reset_index(drop=True),pd.DataFrame(res)],axis=1)

def masks(g,pulse):
    eligible=g.eligible.to_numpy(bool)
    passed=g.flow_pass.to_numpy(bool)
    if pulse:
        eligible=eligible & g[f"burst_ratio_{pulse}"].notna().to_numpy() & g[f"burst_share_{pulse}"].notna().to_numpy()
        passed=passed & (g[f"burst_ratio_{pulse}"]>=1.5).to_numpy()&(g[f"burst_share_{pulse}"]>=.60).to_numpy()
    passed=passed&eligible
    h=g.horizontal.to_numpy(bool);q=g.quality_horizontal.to_numpy(bool)
    return dict(price_all=np.ones(len(g),bool),matched=eligible,horizontal=eligible&h,quality_horizontal=eligible&q,
        flow=passed,flow_no_horizontal=passed&~h,flow_horizontal=passed&h,flow_quality=passed&q,
        flow_fail=eligible&~passed,horizontal_flow_fail=eligible&h&~passed,quality_flow_fail=eligible&q&~passed)

REF={"price_all":"price_all","matched":"matched","horizontal":"matched","quality_horizontal":"horizontal",
     "flow":"matched","flow_no_horizontal":"flow","flow_horizontal":"horizontal","flow_quality":"quality_horizontal",
     "flow_fail":"matched","horizontal_flow_fail":"horizontal","quality_flow_fail":"quality_horizontal"}

def stats(g,ret,exit_ms,mins,amb,mask,duration):
    loc=np.flatnonzero(mask)
    if not len(loc):return dict(n=0,days=0,mean_bps=np.nan,median_bps=np.nan,positive_pct=np.nan,daily_bps=np.nan,executed=0,portfolio_pct=np.nan,dd_pct=np.nan,pf=np.nan,exposure_pct=0.,ambiguities=0)
    ts=g.entry_ms.to_numpy();r=ret[loc];day=(g.decision_ms.to_numpy()[loc]-1)//DAY
    idx=sim.choose(ts[loc],exit_ms[loc])
    m=sim.metrics(r,idx,mins[loc],amb[loc],ts[loc],duration)
    return dict(n=len(loc),days=len(np.unique(day)),mean_bps=r.mean()*100,median_bps=np.median(r)*100,positive_pct=(r>0).mean()*100,
        daily_bps=pd.Series(r*100).groupby(day).mean().mean(),executed=m["executed"],portfolio_pct=m["return_pct"],dd_pct=m["book_dd_pct"],pf=m["pf_cash"],exposure_pct=m["exposure_pct"],ambiguities=m["ambiguous"])

def evaluate(b,e,split,hi):
    """Common 30m path, chronological purge at both split and end.
    ALL_PURGED does not invent continuous opportunities at the split.
    Fixed one-slot/no leverage metrics, plus all opportunity distributions.
    """
    lo=v.ms(START)
    e=e.copy();e["period"]=np.where(e.decision_ms<=split,"DEV","CHECK")
    e["post_evaluable"]=e.entry_ms+max(HORIZONS)*MIN<=np.where(e.period.eq("DEV"),split,hi)
    e["event_id"]=[f"{t}:{r}:{d}" for t,r,d in zip(e.decision_ms,e.rule,e.direction)]
    rows=[];details=[]
    for (rule,direction),g in e[e.post_evaluable].groupby(["rule","direction"],sort=True):
        g=g.sort_values("entry_ms").reset_index(drop=True);path=sim.path_arrays(b,g,max(HORIZONS));ts=g.entry_ms.to_numpy()
        groups=[("DEV",g.period.eq("DEV").to_numpy(),(split-lo)/MIN),("CHECK",g.period.eq("CHECK").to_numpy(),(hi-split)/MIN),("ALL_PURGED",np.ones(len(g),bool),(hi-lo)/MIN)]
        allm={s:masks(g,s) for s in PULSES}
        for h in HORIZONS:
            for tp,sl in BARRIERS:
                en,ex,mins,reason,amb,mfe,mae=sim.outcomes(path,np.full(len(g),direction),tp,sl,h);exms=ts+mins*MIN
                for cost,fees in sim.COSTS.items():
                    ret=sim.net_pct(en,ex,np.full(len(g),direction),*fees)
                    if tp==sl==0:
                        d=g[["event_id"]].copy();d["horizon"]=h;d["cost"]=cost;d["net_bps"]=ret*100;d["mfe_bps"]=mfe*100;d["mae_bps"]=mae*100;details.append(d)
                    for pulse,cohorts in allm.items():
                        for period,pm,duration in groups:
                            if not pm.any():continue
                            vals={k:stats(g,ret,exms,mins,amb,pm&mask,duration) for k,mask in cohorts.items()}
                            for k,x in vals.items():
                                ref=vals[REF[k]]
                                # Matched within-day contrast vs associated reference; descriptive, not causal.
                                days=(g.decision_ms.to_numpy()-1)//DAY
                                aa=pm&cohorts[k];bb=pm&cohorts[REF[k]];shared=np.intersect1d(days[aa],days[bb])
                                diff=[100*(ret[aa&(days==day)].mean()-ret[bb&(days==day)].mean()) for day in shared]
                                rows.append(dict(rule=rule,direction=int(direction),horizon=h,tp=tp,sl=sl,cost=cost,pulse=pulse,period=period,cohort=k,reference=REF[k],
                                    **x,reference_n=ref["n"],reference_bps=ref["mean_bps"],uplift_bps=x["mean_bps"]-ref["mean_bps"],
                                    paired_days=len(shared),paired_uplift_bps=float(np.mean(diff)) if diff else np.nan,
                                    enough=x["n"]>=MIN_CASES and x["days"]>=MIN_DAYS and ref["n"]>=MIN_CASES and ref["days"]>=MIN_DAYS))
        print("SEQ13 EVAL",rule,direction,len(g),flush=True)
    return pd.DataFrame(rows),e,pd.concat(details,ignore_index=True) if details else pd.DataFrame()

def run(root):
    b,p,grid,iv,an,daily,parents=load(root)
    f=features(p);e=attach_structure(candidates(f),iv,an)
    print("SEQ13 CANDIDATES",len(e),"FLOW",int(e.flow_pass.sum()),"HORIZONTAL",int(e.horizontal.sum()),flush=True)
    matrix,events,detail=evaluate(b,e,v.ms(SPLIT),v.ms(END))
    if matrix.empty:raise ValueError("No evaluable opportunities")
    # Predeclared discovery-only ordering; check metrics are appended after ranking.
    keys=["rule","direction","horizon","tp","sl","pulse","cohort"]
    selected=matrix[(matrix.cost=="stress")&matrix.cohort.isin(["flow","flow_horizontal","flow_quality"])].copy()
    dev=selected[selected.period.eq("DEV")].sort_values(["enough","mean_bps","n"],ascending=False).copy();dev["dev_rank"]=np.arange(1,len(dev)+1)
    check=selected[selected.period.eq("CHECK")][keys+["n","days","mean_bps","uplift_bps","enough"]].rename(columns={k:"check_"+k for k in ["n","days","mean_bps","uplift_bps","enough"]})
    rank=dev.merge(check,on=keys,how="left",validate="one_to_one")
    out=Path(root)/"sequential_v13";out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-",dir=out) as tmp:
        tmp=Path(tmp)
        frames={"events.csv.gz":events,"matrix.csv.gz":matrix,"outcomes_time.csv.gz":detail,"ranking.csv.gz":rank,
                "minutes.csv.gz":p[["close_ms","valid",*FIELDS]],"flow5s.csv.gz":grid}
        for n,x in frames.items():a.atomic_csv(x,tmp/n)
        daily.to_csv(tmp/"coverage.csv",index=False)
        man=dict(version=VERSION,status="EXPLORATORY_NOT_BLIND",start=START,split=SPLIT,end_exclusive=END,
            plan=PLAN,parents=parents,costs=sim.COSTS,horizons=HORIZONS,pulses=PULSES,barriers=BARRIERS,min_cases=MIN_CASES,min_days=MIN_DAYS,
            days=len(daily),valid_minutes=int(daily.valid.sum()),required_minutes=int(daily.required.sum()),opportunities=len(e),evaluable=int(events.post_evaluable.sum()),flow_candidates=int(e.flow_pass.sum()),matrix_rows=len(matrix),
            hashes={n:v.sha(tmp/n) for n in [*frames,"coverage.csv"]})
        rid=hashlib.sha256(json.dumps(man,sort_keys=True).encode()).hexdigest()[:16];target=out/rid
        if target.exists():
            if not (target/"manifest.json").is_file() or any(v.sha(target/n)!=h for n,h in man["hashes"].items()):raise ValueError("Existing incomplete run")
        else:
            target.mkdir()
            for n in man["hashes"]:os.replace(tmp/n,target/n)
            a.atomic_json(man,target/"manifest.json")
        a.atomic_json({"run":rid},out/"latest.json")
    print("SEQ13 COMPLETE",len(matrix),target,flush=True)
    return man,target

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--root",type=Path,default=a.ROOT);args=parser.parse_args();run(args.root)
if __name__=="__main__":main()

"""Long-only event study. Costs are round-trip scenarios in basis points."""
import numpy as np
import pandas as pd


def study(panel, events_path=None):
    """Equal-weight observations, sampled every 15 minutes. All clocks are UTC."""
    cols = ("ts symbol open ret_1h ret_4h btc_1h rank_1h rank_4h rank_flow "
            "breadth rvol_1h acceleration share_change delta_pct oi_change top_minutes state").split()
    p = panel[cols].sort_values(["symbol", "ts"]).reset_index(drop=True)
    t = pd.to_datetime(p.ts, utc=True)
    if p.duplicated(["symbol", "ts"]).any():
        raise ValueError("Duplicate symbol and timestamp")
    g = p.groupby("symbol", observed=True, sort=False)
    prior = g.rank_1h.shift().where(t.diff().eq(pd.Timedelta(minutes=5)))
    # Bar labelled t+10 opens at t+5, allowing five minutes after decision.
    entry = g.open.shift(-2)
    base = t.dt.minute.mod(15).eq(0) & p.rank_flow.notna()
    clock = t[base].drop_duplicates().sort_values().reset_index(drop=True)
    if clock.empty:
        raise ValueError("No eligible timestamps")
    cut = clock.iloc[int(len(clock) * .7)]
    q = p.loc[base].copy()
    qt = t[base]
    top = q.rank_1h.le(10)
    flow = q.rank_flow.le(10)
    momentum = (q.groupby("ts").ret_1h.rank(ascending=False) +
                q.groupby("ts").ret_4h.rank(ascending=False))
    momentum = momentum.groupby(q.ts).rank(method="first").le(10)
    btc = q.symbol.isin(["BTC", "BTCUSDT"])
    btc_share = q.share_change.where(btc).groupby(q.ts).transform("first")
    relative_share = q.share_change - btc_share
    cases = {}
    for k in (5, 10, 20):
        cases["F01", f"flow_top{k}"] = q.rank_flow.le(k)
    cases.update({
        ("F01", "universe"): q.rank_flow.notna(),
        ("F02", "1h_top10"): top, ("F02", "4h_top10"): q.rank_4h.le(10),
        ("F03", "both_top10"): top & q.rank_4h.le(10),
        ("F04", "entrant"): top & prior[base].gt(10),
        ("F04", "persistent"): top & prior[base].le(10),
        ("F05", "accelerating"): flow & q.acceleration.gt(1),
        ("F05", "decelerating"): flow & q.acceleration.le(1),
        ("F06", "share_gain_vs_btc"): flow & ~btc & relative_share.gt(0),
        ("F06", "share_flat_loss_vs_btc"): flow & ~btc & relative_share.le(0),
        ("F07", "oi_delta_volume"): flow & q.oi_change.gt(0) & q.delta_pct.gt(0) & q.rvol_1h.gt(1),
        ("F08", "exhaustion"): q.state.eq("Exhaustion"),
        ("F08", "leadership"): q.state.eq("Leadership"),
        ("F09", "top_30m_plus"): top & q.top_minutes.ge(30),
        ("F09", "top_under_30m"): top & q.top_minutes.lt(30),
        ("F11", "btc_negative"): flow & q.btc_1h.lt(0),
        ("F11", "btc_nonnegative"): flow & q.btc_1h.ge(0),
        ("F12", "flow_top10"): flow, ("F12", "momentum_top10"): momentum,
    })
    cases["F04","one_hour_plus"]=top & q.top_minutes.ge(60)
    for start,stop in [(0,15),(15,30),(30,60),(60,120),(120,240)]:
        cases['F09',f'min_{start}_{stop}']=top & (q.top_minutes>start) & (q.top_minutes<=stop)
    for up in [True,False]:
        for buy in [True,False]:
            for hot in [True,False]:
                oi=(q.oi_change>0) if up else (q.oi_change<=0)
                direction=(q.delta_pct>0) if buy else (q.delta_pct<=0)
                volume=(q.rvol_1h>=1) if hot else (q.rvol_1h<1)
                cases['F07',f'oi_up_{int(up)}_buyers_{int(buy)}_hot_{int(hot)}']=flow & oi & direction & volume
    for name in ['Emerging','Expansion','Distribution','Inactive']:
        cases['F08',name]=q.state.eq(name)
    cases['F11','btc_negative_weak_breadth']=flow & q.btc_1h.lt(0) & q.breadth.lt(30)
    cases['F11','btc_negative_strong_breadth']=flow & q.btc_1h.lt(0) & q.breadth.ge(50)
    if events_path:
        from .lux import _events
        events=_events(events_path)
        if events.isna().any().any() or not ((events.signal_ms-events.asof_ms==1800000)&(events.signal_ms%1800000==0)).all():
            raise ValueError("Activaciones no confirmadas")
        events['ts']=pd.to_datetime(events.signal_ms,unit='ms',utc=True)
        keys=['ts','symbol']
        triggered=pd.MultiIndex.from_frame(q[keys]).isin(pd.MultiIndex.from_frame(events[keys]))
        cases['F10','lux_flow_top10']=triggered & flow
        cases['F10','lux_rest']=triggered & ~flow
        cases['F10','lux_both']=triggered & top & q.rank_4h.le(10)
    rows = []
    for horizon in (15, 60, 240):
        bars = 2 + horizon // 5
        end = qt + pd.Timedelta(minutes=bars * 5)
        future_ts = g.ts.shift(-bars)[base]
        valid = pd.to_datetime(future_ts, utc=True).eq(end)
        gross = ((g.open.shift(-bars)[base] / entry[base] - 1) * 10000).where(valid)
        universe = gross.groupby(qt).transform("mean")
        momentum_control = gross.where(momentum).groupby(qt).transform("mean")
        for split, mask in [("development", end.lt(cut)), ("holdout", qt.ge(cut))]:
            for (question, cohort), members in cases.items():
                values = gross[mask & members].dropna()
                control = momentum_control if question == "F12" else universe
                excess = values - control.loc[values.index]
                rows.append(dict(question=question, cohort=cohort, horizon=horizon,
                                 split=split, n=len(values), days=qt[values.index].dt.normalize().nunique(),
                                 gross_bps=values.mean(), net_bps=values.mean()-12,
                                 stress_bps=values.mean()-16, positive_pct=values.gt(12).mean()*100,
                                 excess_bps=excess.mean()))
    return pd.DataFrame(rows)

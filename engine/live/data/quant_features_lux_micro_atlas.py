"""LUX Micro historical inspection; frozen native 5m detector, no orders.
Input: verified 102-day BTC 1m export; UTC exclusive closes.
"""
import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_v1 as v
from engine.live.data import quant_features_lux_micro_retest_v11 as retest

ROOT = Path("reports/quant_features_v1/lux_micro_atlas_btc")
TF = 5
STEP = TF * v.MIN
FLOW_FIELDS = ["buy_quote", "sell_quote", "delta_quote"]
DERIVED = ("bars_5m.csv.gz", "contacts.csv.gz", "signals.csv.gz",
           "retests.csv.gz", "maps.csv.gz", "prior_flow5.csv.gz")


def atomic_csv(frame, path):
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp.gz")
    frame.to_csv(tmp, index=False, compression="gzip")
    os.replace(tmp, p)


def atomic_json(data, path):
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(tmp, p)


def load_price(root):
    root = Path(root)
    meta = json.loads((root / "price_manifest.json").read_text())
    path = root / "bars_1m.csv.gz"
    if meta["symbol"] != "BTCUSDT" or meta["market"] != "BINANCE_USDM" or v.sha(path) != meta["sha256"]:
        raise ValueError("Price manifest, symbol or SHA mismatch")
    b = v.validate(pd.read_csv(path, float_precision="round_trip"))
    lo, hi = v.ms(meta["warmup_start"]), v.ms(meta["end_exclusive"])
    if len(b) != meta["rows"] or not np.array_equal(b.close_ms, np.arange(lo + v.MIN, hi + v.MIN, v.MIN)):
        raise ValueError("Incomplete price grid")
    return b, meta


def pre_maps(b, start):
    """Save nearest PRE bands per side, not a retrospective full atlas.
    Each map at target close was available at the previous close.
    """
    t, h, l, c = [b[k].to_numpy() for k in ("close_ms", "high", "low", "close")]
    mem = v.Memory(TF)
    rows = []
    for i, now in enumerate(t):
        if i and now > start:
            active = mem.active()
            for side in (1, -1):
                q = [x for x in active if x["side"] == side]
                q.sort(key=lambda x: (abs(x["center"] - c[i-1]), x["level_id"]))
                for r in q[:3]:
                    assert r["level_first_known_ms"] <= t[i-1]
                    rows.append(dict(**r, cut_ms=int(now), map_available_ms=int(t[i-1])))
        mem.update(i, t, h, l)
    return pd.DataFrame(rows)


def prior_flow(root, b5, price_meta):
    """Reuse V151 STRICT export, verifying its price parent and audit parity.
    It has NO 1m or subminute price-cell history.
    """
    root = Path(root)
    plan = json.loads((root / "prior_flow_plan.json").read_text())
    if plan["mode"] != "STRICT" or plan["tf"] != TF:
        raise ValueError("Unexpected flow plan")
    if plan["price"]["sha256"] not in [x["sha256"] for x in price_meta["sources"]]:
        raise ValueError("Prior flow price parent not in price manifest")
    f = pd.read_csv(root / "strict_flow.csv.gz")
    a = pd.read_csv(root / "flow_audit.csv.gz")
    if not f.close_ms.equals(a.close_ms) or not f.valid.equals(a.strict_valid):
        raise ValueError("Prior strict audit mismatch")
    if not np.array_equal(np.diff(f.close_ms), np.full(len(f)-1, STEP)):
        raise ValueError("Noncontiguous prior flow grid")
    z = a.merge(b5, on="close_ms", validate="one_to_one")
    if len(z) != len(a):
        raise ValueError("Prior flow outside price grid")
    expected = {"open":"expected_open", "high":"expected_high", "low":"expected_low",
                "close":"expected_close", "volume":"expected_base", "quote_volume":"expected_quote"}
    for col, ref in expected.items():
        if not np.allclose(z[col], z[ref], rtol=1e-9, atol=1e-7):
            raise ValueError("Prior price mismatch: " + col)
    valid = f.valid
    ff = f.loc[valid, FLOW_FIELDS].to_numpy()
    if not np.isfinite(ff).all() or (ff[:, :2] < 0).any() or not np.allclose(ff[:,0]-ff[:,1],ff[:,2],rtol=1e-7,atol=.01):
        raise ValueError("Invalid prior monetary flow")
    f.loc[~valid, FLOW_FIELDS] = np.nan
    f["quality"] = a.quality
    f["source"] = "V151 STRICT previo"
    return f


def flow_features(b5, f):
    """Causal flow features, requiring 12 complete preceding 5m bars.
    Missing flow stays NaN. No mixing of reconstruction sources.
    """
    x = b5.merge(f[["close_ms", "valid", *FLOW_FIELDS]], on="close_ms", how="left",
                 validate="one_to_one").sort_values("close_ms")
    x["valid"] = x.valid.eq(True)
    for k in FLOW_FIELDS: x[k] = pd.to_numeric(x[k], errors="coerce").astype(float)
    x.loc[~x.valid, FLOW_FIELDS] = np.nan
    x["total"] = x.buy_quote + x.sell_quote
    x["buy_share"] = x.buy_quote / x.total.where(x.total > 0)
    x["sell_share"] = x.sell_quote / x.total.where(x.total > 0)
    for k in ("buy_quote", "sell_quote", "total"):
        base = x[k].shift().rolling(12, min_periods=12).median()
        x[k+"_ratio"] = x[k] / base.where(base > 0)
    x["price_change_bps"] = (x.close / x.close.shift() - 1) * 10000
    x["delta_share"] = x.delta_quote / x.total.where(x.total > 0)
    return x


def annotate(contacts, features):
    """Simultaneous closed-bar research labels, no execution or future input."""
    cols = ["close_ms", "valid", *FLOW_FIELDS, "buy_share", "sell_share",
            "buy_quote_ratio", "sell_quote_ratio", "total_ratio", "price_change_bps", "delta_share"]
    z = contacts.merge(features[cols].rename(columns={"close_ms":"contact_ms"}), on="contact_ms", how="left", validate="many_to_one")
    z["valid"] = z.valid.eq(True)
    upper = z.side.eq(1)
    z["adverse_share"] = np.where(upper, z.buy_share, z.sell_share)
    z["adverse_ratio"] = np.where(upper, z.buy_quote_ratio, z.sell_quote_ratio)
    z["advance_atr"] = abs(z.price_change_bps / 10000 * z.close / (1 + z.price_change_bps/10000)) / z.atr.where(z.atr > 0)
    complete = z.valid & z.adverse_ratio.notna() & z.advance_atr.notna()
    z["absorption_candidate"] = complete & z.defense & (z.adverse_share >= .60) & (z.adverse_ratio >= 1.5) & (z.advance_atr <= .35)
    z["break_aggression"] = complete & z.breakout & (z.adverse_share >= .60) & (z.adverse_ratio >= 1.5) & (z.advance_atr >= .5)
    z["flow_state"] = np.select([~z.valid, ~complete, z.absorption_candidate, z.break_aggression],
        ["Sin flujo válido", "Sin baseline completo", "Posible absorción", "Ruptura con agresión"], default="Flujo observado")
    return z


def prepare(root):
    root = Path(root)
    b, meta = load_price(root)
    b5 = v.aggregate(b, TF)
    start, end = v.ms(meta["start"]), v.ms(meta["end_exclusive"])
    print("MICRO STRUCTURES",len(b5),flush=True)
    levels, contacts, signals = v.scan(b5, TF, start, end)
    if contacts.empty or signals.empty:
        raise ValueError("No structure observations")
    assert (contacts.level_first_known_ms < contacts.contact_ms).all()
    roots = signals[signals.rule.eq("ALL_BREAK")].assign(period="ALL")
    rr, _ = retest.scan(roots, b5, TF)
    # No retrospective event fields: only closed-stage fields emitted by V1.1.
    rr = rr[~rr.rule.eq("BREAK")].copy()
    print("MICRO RETESTS",len(rr),flush=True)
    maps = pre_maps(b5, start)
    ff = prior_flow(root, b5, meta)
    frames = (b5, contacts, signals, rr, maps, ff)
    for n, frame in zip(DERIVED, frames):
        atomic_csv(frame, root / n)
    inputs = ["price_manifest.json","bars_1m.csv.gz","prior_flow_plan.json","strict_flow.csv.gz","flow_audit.csv.gz"]
    out = dict(version="LUX_MICRO_ATLAS_V1",symbol="BTCUSDT",market="BINANCE_USDM",
        start=meta["start"],end_exclusive=meta["end_exclusive"],bars_1m=len(b),bars_5m=len(b5),
        study_bars_5m=int((b5.close_ms>start).sum()), levels=len(levels),contacts=len(contacts),
        signals=len(signals),retest_stages=len(rr),prior_flow_bars=len(ff),prior_flow_valid=int(ff.valid.sum()),
        detector="LUX MICRO V1 frozen; V1.1 retest; 5m PRE memory",
        hashes={n:v.sha(root/n) for n in [*inputs,*DERIVED]})
    atomic_json(out,root/"atlas_manifest.json")
    print(json.dumps({k:x for k,x in out.items() if k!="hashes"},indent=2),flush=True)
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["prepare"])
    p.add_argument("--root",type=Path,default=ROOT)
    a=p.parse_args()
    prepare(a.root)

if __name__=="__main__":main()

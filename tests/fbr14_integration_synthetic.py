"""Opt-in integration test. REAL November reference, SYNTHETIC December flow.
Uses temp directory; no synthetic result ever written to original atlas.
"""
import argparse, pathlib, tempfile
import numpy as np
import pandas as pd
from engine.live.data import quant_features_lux_micro_failed_break_v14 as f
from engine.live.data import quant_features_lux_micro_atlas as a
from engine.live.data import quant_features_lux_micro_v1 as v

ap=argparse.ArgumentParser();ap.add_argument("--root",type=pathlib.Path,default=a.ROOT);ap.add_argument("--reference",type=pathlib.Path,required=True)
args=ap.parse_args();src=args.root.resolve();ref=args.reference.resolve();rng=np.random.default_rng(145)
with tempfile.TemporaryDirectory(prefix="fbr14-synthetic-") as tmp:
    root=pathlib.Path(tmp)
    for n in ["atlas_manifest.json","price_manifest.json","bars_1m.csv.gz"]:
        (root/n).symlink_to(src/n)
    p,meta=a.load_price(root)
    for day in range(v.ms(f.DEC_START),v.ms(f.DEC_END),f.DAY):
        name=v.utc(day)[:10];base=root/"agg_days"/name;base.mkdir(parents=True)
        q=p[p.close_ms.between(day+f.MIN,day+f.DAY)].copy().reset_index(drop=True)
        share=rng.uniform(.05,.95,len(q));q["buy_quote"]=share*q.quote_volume;q["sell_quote"]=(1-share)*q.quote_volume;q["delta_quote"]=q.buy_quote-q.sell_quote
        q["valid"]=rng.random(len(q))>.10;q["quality"]=np.where(q.valid,"MATCH_LOCAL_STRICT","OHLCV_MISMATCH")
        cells=[]
        for side in ["buy","sell"]:
            cells.append(pd.DataFrame(dict(time_ms=q.close_ms-f.MIN+(0 if side=="buy" else 30000),close_ms=q.close_ms,side=side.upper(),
                quote=q[side+"_quote"],qty=q[side+"_quote"]/q.close,records=1,max_trade=q[side+"_quote"],
                valid=q.valid,price_bin=1,vwap=q.close)))
        c=pd.concat(cells,ignore_index=True);q.loc[~q.valid,f.FIELDS]=np.nan
        a.atomic_csv(q,base/"flow1.csv.gz");a.atomic_csv(c,base/"cells.csv.gz")
        a.atomic_json(dict(version="MICRO_AGG_LOCAL_STRICT_V1",date=name,price_sha256=meta["sha256"],valid_minutes=int(q.valid.sum()),
            valid_5m=int(q.valid.to_numpy().reshape(-1,5).all(axis=1).sum()),records=len(c),archive_sha256="SYNTHETIC_TEST_ONLY",
            hashes={n:v.sha(base/n) for n in ["flow1.csv.gz","cells.csv.gz"]}),base/"manifest.json")
    m,out=f.run(root,reference=ref)
    assert len(m["assessment"])==2
    matrix=pd.read_csv(out/"matrix.csv.gz")
    assert len(matrix)==64
    r=matrix[(matrix.period=="NOV_ALL")&(matrix.horizon==45)&(matrix.cost=="base")&(matrix.cohort=="flow")].iloc[0]
    assert r.n==74 and abs(r.portfolio_pct-3.3213433301495066)<1e-6
    import sys
    sys.path.append("/usr/lib/python3/dist-packages")
    from dashboard.views.quant_features_lux_micro_failed_break_v14_view import cohorts_chart,equity_chart,case_chart
    z=matrix[(matrix.period=="DEC_HOLDOUT")&(matrix.horizon==45)&(matrix.cost=="base")]
    assert cohorts_chart(z).to_json()
    books=pd.read_csv(out/"ledger.csv.gz");assert equity_chart(books[(books.period=="DEC_HOLDOUT")&(books.horizon==45)&(books.cost=="base")],"DEC_HOLDOUT").to_json()
    e=pd.read_csv(out/"events.csv.gz");r=e[(e.period=="DEC_HOLDOUT")&e.post_evaluable].iloc[0]
    assert case_chart(p,pd.read_csv(out/"minutes.csv.gz"),pd.read_csv(out/"flow5s.csv.gz"),r,45,True).to_json()
    print("SYNTHETIC DECEMBER INTEGRATION OK; November replay confirmed, 64 rows, no empirical December outcomes")

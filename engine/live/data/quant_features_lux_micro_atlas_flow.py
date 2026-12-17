"""BTC USD-M futures historical aggTrades; bounded daily archive downloads.
Separate reconstruction from old V151 STRICT; never overwrite old caches.
"""
import argparse
import hashlib
import os
import re
import shutil
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from engine.live.data import quant_features_lux_micro_atlas as atlas
from engine.live.data import quant_features_lux_micro_v1 as v

DAY=1440*v.MIN
URL="https://data.binance.vision/data/futures/um/daily/aggTrades/BTCUSDT"
MAX_FILE=512*1024**2
MAX_RECORDS=8_000_000
MAX_CELL_ROWS=1_500_000
MIN_FREE=2*1024**3
FIELDS=["id","price","qty","first","last","time","maker"]
CELL_FIELDS=["time_ms","price_bin","side","quote","qty","records","max_trade"]


def checksum(path):
    fields=Path(path).read_text(encoding="utf-8").split()
    if not fields or not re.fullmatch(r"[0-9a-fA-F]{64}",fields[0]):
        raise ValueError("Invalid checksum "+str(path))
    return fields[0].lower()


def fetch(url,path,limit):
    req=urllib.request.Request(url,headers={"User-Agent":"UQ-LUX-MICRO/1.0"})
    p=Path(path);tmp=p.with_name(p.name+".part")
    try:
        with urllib.request.urlopen(req,timeout=90) as r, tmp.open("wb") as out:
            total=0
            while True:
                chunk=r.read(1024*1024)
                if not chunk:break
                total+=len(chunk)
                if total>limit or shutil.disk_usage(p.parent).free<MIN_FREE:
                    raise ValueError("Disk reserve or archive size limit")
                out.write(chunk)
        os.replace(tmp,p)
    finally:
        if tmp.exists():tmp.unlink()


def archives(root, reuse, day, download):
    name=f"BTCUSDT-aggTrades-{day}.zip"
    cache=root/"agg_cache";cache.mkdir(exist_ok=True)
    candidates=[cache/name]
    for parent in reuse:
        if parent.exists():candidates.extend(sorted(parent.rglob(name)))
    for p in dict.fromkeys(candidates):
        ck=p.with_name(p.name+".CHECKSUM")
        if p.is_file() and ck.is_file():
            h=checksum(ck)
            if v.sha(p)!=h:
                raise ValueError("Archive SHA mismatch: "+str(p))
            return p,h,"REUSED"
    if not download:raise FileNotFoundError(name+" (no verified local archive; use --download)")
    if shutil.disk_usage(cache).free < MIN_FREE+MAX_FILE:
        raise ValueError("Insufficient free space")
    p=cache/name;ck=cache/(name+".CHECKSUM")
    fetch(f"{URL}/{name}.CHECKSUM",ck,4096)
    h=checksum(ck)
    staging=cache/(name+".verified_pending")
    try:
        fetch(f"{URL}/{name}",staging,MAX_FILE)
        if v.sha(staging)!=h:raise ValueError("Downloaded checksum mismatch "+name)
        os.replace(staging,p)
    finally:
        if staging.exists():staging.unlink()
    return p,h,"DOWNLOADED"


def aggregate_archive(path,lo,hi,chunk_size=100_000):
    minute_parts=[];cell_parts=[];last_id=last_time=None;gaps=0;count=0;cell_count=0
    with zipfile.ZipFile(path) as z:
        files=[i for i in z.infolist() if not i.is_dir()]
        if len(files)!=1 or not files[0].filename.lower().endswith(".csv") or files[0].file_size>5*1024**3:
            raise ValueError("Unexpected archive contents")
        member=files[0]
        with z.open(member) as f:
            line=f.readline().decode("utf-8-sig").strip().split(",")
        header=not line[0].strip().isdigit()
        if len(line)!=7 or (header and line[0].strip().lower().replace(" ","_") not in ("agg_trade_id","aggregate_tradeid","aggregate_trade_id","aggtradeid")):
            raise ValueError("Unexpected aggTrades format")
        with z.open(member) as f:
            for x in pd.read_csv(f,header=None,names=FIELDS,skiprows=int(header),chunksize=chunk_size,
                                 dtype={"id":"int64","first":"int64","last":"int64","time":"int64","maker":str}):
                if x.empty:continue
                maker=x.maker.str.lower().str.strip()
                if not maker.isin(["true","false"]).all():raise ValueError("Invalid maker flag")
                for k in ("price","qty"):
                    x[k]=pd.to_numeric(x[k],errors="raise")
                    if not np.isfinite(x[k]).all() or not (x[k]>0).all():raise ValueError("Invalid "+k)
                if not x.time.between(lo,hi-1).all() or (np.diff(x.time)<0).any() or (np.diff(x.id)<=0).any() or (x["first"]>x["last"]).any():
                    raise ValueError("Archive timestamp/id order or interval violation")
                if last_id is not None:
                    if x.id.iloc[0]<=last_id or x.time.iloc[0]<last_time:raise ValueError("Overlapping chunks")
                    gaps+=int(x.id.iloc[0]!=last_id+1)
                gaps+=int((np.diff(x.id)!=1).sum())
                last_id=int(x.id.iloc[-1]);last_time=int(x.time.iloc[-1]);count+=len(x)
                if count>MAX_RECORDS:raise ValueError("Daily record budget exceeded")
                x["quote"]=x.price*x.qty
                x["side"]=np.where(maker=="true","SELL","BUY")
                x["buy_quote"]=x.quote.where(x.side=="BUY",0.)
                x["sell_quote"]=x.quote.where(x.side=="SELL",0.)
                x["close_ms"]=(x.time//v.MIN+1)*v.MIN
                m=x.groupby("close_ms",sort=True).agg(open=("price","first"),high=("price","max"),low=("price","min"),close=("price","last"),
                    volume=("qty","sum"),quote_volume=("quote","sum"),buy_quote=("buy_quote","sum"),sell_quote=("sell_quote","sum"),records=("id","size")).reset_index()
                minute_parts.append(m)
                x["time_ms"]=(x.time//5000)*5000
                x["price_bin"]=np.floor(np.log(x.price)/np.log1p(.0001)).astype("int64")
                c=x.groupby(["time_ms","price_bin","side"],sort=False).agg(quote=("quote","sum"),qty=("qty","sum"),records=("id","size"),max_trade=("quote","max")).reset_index()
                cell_count+=len(c)
                if cell_count>MAX_CELL_ROWS:raise ValueError("Daily cell budget exceeded")
                cell_parts.append(c)
    if not count:raise ValueError("Empty aggTrades archive")
    m=pd.concat(minute_parts).groupby("close_ms",sort=True).agg(open=("open","first"),high=("high","max"),low=("low","min"),close=("close","last"),
        volume=("volume","sum"),quote_volume=("quote_volume","sum"),buy_quote=("buy_quote","sum"),sell_quote=("sell_quote","sum"),records=("records","sum")).reset_index()
    c=pd.concat(cell_parts).groupby(["time_ms","price_bin","side"],sort=True).agg(quote=("quote","sum"),qty=("qty","sum"),records=("records","sum"),max_trade=("max_trade","max")).reset_index()
    if int(c.records.sum())!=count or int(m.records.sum())!=count:raise ValueError("Aggregation loss")
    return m,c,dict(records=count,id_gap_transitions=gaps)


def audit_minutes(price,observed):
    """Strict local audit: OHLC match and quote/base match to rounding tolerance.
    Not equivalent to V151; keep own source label and do NOT impute missing.
    Binance agg timestamps may assign boundary executions to other minutes.
    """
    x=price.merge(observed,on="close_ms",how="left",suffixes=("_ref",""),validate="one_to_one")
    ok=x.records.notna()
    for k in ("open","high","low","close"):
        ok &= np.isclose(x[k],x[k+"_ref"],rtol=0,atol=1e-7)
    for k in ("volume","quote_volume"):
        ok &= np.isclose(x[k],x[k+"_ref"],rtol=1e-8,atol=1e-6)
    x["valid"]=ok
    x["delta_quote"]=x.buy_quote-x.sell_quote
    x["quality"]=np.where(ok,"MATCH_LOCAL_STRICT",np.where(x.records.isna(),"MISSING","OHLCV_MISMATCH"))
    x.loc[~ok,["buy_quote","sell_quote","delta_quote"]]=np.nan
    return x


def five_from_minutes(m):
    x=m.copy()
    x["bucket"]=((x.close_ms-1)//atlas.STEP+1)*atlas.STEP
    g=x.groupby("bucket",sort=True)
    out=g.agg(n=("close_ms","size"),first=("close_ms","first"),last=("close_ms","last"),n_valid=("valid","sum"),
        buy_quote=("buy_quote","sum"),sell_quote=("sell_quote","sum"),delta_quote=("delta_quote","sum")).reset_index().rename(columns={"bucket":"close_ms"})
    out["valid"]=(out.n==5)&(out.n_valid==5)&(out["first"]==out.close_ms-4*v.MIN)&(out["last"]==out.close_ms)
    out.loc[~out.valid,atlas.FLOW_FIELDS]=np.nan
    out["source"]="aggTrades STRICT_LOCAL"
    return out


def run_day(root,price,meta,day,reuse,download):
    lo=v.ms(day);hi=lo+DAY
    p=price[price.close_ms.between(lo+v.MIN,hi)]
    if len(p)!=1440:raise ValueError("Day outside complete BTC candle grid")
    base=root/"agg_days"/day;base.mkdir(parents=True,exist_ok=True)
    manifest=base/"manifest.json"
    import json
    if manifest.exists():
        a=json.loads(manifest.read_text())
        if a["price_sha256"]==meta["sha256"] and all(v.sha(base/n)==h for n,h in a["hashes"].items()):
            print("MICRO AGG SKIP",day,a["valid_minutes"],"/1440",flush=True);return
        raise ValueError("Existing day manifest differs; inspect before replacing")
    path,h,mode=archives(root,reuse,day,download)
    m,c,stats=aggregate_archive(path,lo,hi)
    a=audit_minutes(p,m)
    # Preserve observed price cells for diagnosis, never include failed minutes in validated chart totals.
    c["close_ms"]=(c.time_ms//v.MIN+1)*v.MIN
    c=c.merge(a[["close_ms","valid"]],on="close_ms",validate="many_to_one",how="left")
    c["vwap"]=c.quote/c.qty
    if shutil.disk_usage(base).free<MIN_FREE:raise ValueError("Disk reserve")
    atlas.atomic_csv(a,base/"flow1.csv.gz")
    atlas.atomic_csv(c,base/"cells.csv.gz")
    f=five_from_minutes(a)
    atlas.atomic_csv(f,base/"flow5.csv.gz")
    atlas.atomic_json(dict(version="MICRO_AGG_LOCAL_STRICT_V1",date=day,archive_sha256=h,archive_path=str(path),archive_mode=mode,
       price_sha256=meta["sha256"],valid_minutes=int(a.valid.sum()),valid_5m=int(f.valid.sum()),**stats,
       hashes={n:v.sha(base/n) for n in ("flow1.csv.gz","cells.csv.gz","flow5.csv.gz")}),manifest)
    print("MICRO AGG",day,mode,stats["records"],"valid minutes",int(a.valid.sum()),"/1440; 5m",int(f.valid.sum()),"/288",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=atlas.ROOT)
    p.add_argument("--start",required=True);p.add_argument("--end",required=True,help="Exclusive UTC")
    p.add_argument("--reuse-root",type=Path,action="append",default=[])
    p.add_argument("--download",action="store_true")
    p.add_argument("--max-days",type=int,default=7)
    a=p.parse_args()
    lo,hi=v.ms(a.start),v.ms(a.end)
    if lo%DAY or hi%DAY or not 0<(hi-lo)//DAY<=a.max_days:raise ValueError("Use full UTC days within explicit max-days")
    price,meta=atlas.load_price(a.root)
    if lo<v.ms(meta["start"]) or hi>v.ms(meta["end_exclusive"]):raise ValueError("Requested days outside verified price period")
    reuse=a.reuse_root or [Path("reports/quant_features_v1/aggtrades_footprint")]
    failed=[]
    for d in range(lo,hi,DAY):
        day=pd.Timestamp(d,unit="ms",tz="UTC").strftime("%Y-%m-%d")
        try:run_day(a.root,price,meta,day,reuse,a.download)
        except Exception as e:
            print("MICRO AGG ERROR",day,type(e).__name__,str(e),flush=True);failed.append(day)
        time.sleep(.5)
    if failed:raise SystemExit("Incomplete days: "+", ".join(failed))

if __name__=="__main__":main()

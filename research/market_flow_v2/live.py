"""Read closed market bars without opening any producer database for writes."""
from contextlib import closing
from pathlib import Path
import numpy as np
import sqlite3
import json
import os

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OHLC = ["open", "high", "low", "close"]


def _aggregate(raw, minutes, start, end):
    raw = raw.loc[(raw.ts >= start) & (raw.ts < end)].copy()
    raw = raw.loc[raw.ts.eq(raw.ts.dt.floor(f"{minutes}min"))]
    raw = raw.sort_values("ts").drop_duplicates(["symbol", "ts"], keep="last")
    for col in OHLC + ["volume", "quote", "trades", "buy", "oi"]:
        raw[col] = pd.to_numeric(raw.get(col, float("nan")), errors="coerce")
    raw = raw.dropna(subset=OHLC)
    raw["proxy"] = raw.quote.isna() & raw.volume.notna()
    raw["quote"] = raw.quote.fillna(raw.volume * raw.close)
    raw["ts"] = raw.ts.dt.floor("5min") + pd.Timedelta(minutes=5)
    groups = raw.groupby(["symbol", "ts"], sort=False)
    count = 5 // minutes
    bars = groups.agg(open=("open","first"), high=("high","max"), low=("low","min"),
                      close=("close","last"), proxy=("proxy","any"))
    bars[["quote","trades","buy"]] = groups[["quote","trades","buy"]].sum(min_count=count)
    bars["oi"] = raw.drop_duplicates(["symbol","ts"], keep="last").set_index(["symbol","ts"]).oi
    return bars.loc[groups.size().eq(count)].reset_index()


def _redis_bars(start, end):
    import redis
    from engine.live.data.market_intelligence_live_v11 import parse_candles

    universe = Path(os.environ.get("MARKET_FLOW_V2_UNIVERSE", ROOT/"refs/market_intelligence_v1_symbols.txt"))
    symbols = sorted(set(universe.read_text().split()) | {"BTCUSDT"})
    result = []
    with redis.Redis.from_url(os.environ.get("MARKET_FLOW_V2_REDIS_URL","redis://{}:{}/{}".format(os.getenv("REDIS_HOST","127.0.0.1"),os.getenv("REDIS_PORT","6379"),os.getenv("REDIS_DB","0"))),
                              socket_timeout=8, socket_connect_timeout=1) as client:
        for i in range(0,len(symbols),40):
            batch = symbols[i:i+40]
            pipe = client.pipeline(transaction=False)
            for symbol in batch:
                pipe.lrange(f"market-data:v1:history:{symbol}:5m", -2304, -1)
            for tf in ("1h","4h"):
                for symbol in batch:
                    pipe.lrange(f"market-data:v1:history:{symbol}:{tf}", -60, -1)
            records=pipe.execute()
            for idx,(symbol, rows) in enumerate(zip(batch,records)):
                parsed = []
                for row in rows:
                    try:
                        candle = json.loads(row)
                        if isinstance(candle,dict):
                            parsed.append(candle)
                    except ValueError:
                        continue
                raw = parse_candles(parsed, "5m", end.value//10**6)
                if raw.empty:
                    continue
                extra = {}
                for candle in parsed:
                    try:
                        t = int(candle["timestamp"])+300000
                    except (ValueError, TypeError, KeyError):
                        continue
                    q = next((candle[k] for k in ("quoteVolume","quote_volume","quote_asset_volume")
                              if candle.get(k) is not None), None)
                    extra[t] = (q is None, candle.get("trades"),candle.get("taker_buy_quote"),q)
                extras = pd.DataFrame.from_dict(extra, orient="index",columns=["proxy","trades","buy","actual"])
                raw = raw.join(extras)
                raw["quote"] = pd.to_numeric(raw.actual, errors="coerce").fillna(raw.quote_volume)
                for k in ["trades","buy"]:
                    raw[k] = pd.to_numeric(raw[k], errors="coerce")
                raw["ts"] = pd.to_datetime(raw.index,unit="ms",utc=True)
                raw = raw.loc[raw.ts > start]
                if len(raw):
                    for j,(tf,minutes) in enumerate([("1h",60),("4h",240)],start=1):
                        native=parse_candles(records[j*len(batch)+idx],tf,end.value//10**6)
                        if native.empty:
                            continue
                        step=minutes*60000
                        # Fallback uses only 42 native bars ending before the rolling window.
                        median=native.quote_volume.rolling(42).median()
                        median=median.where(native.index.to_series().diff(41)==41*step)
                        anchor=raw.index.to_numpy()//step*step-step
                        raw["baseline_"+tf]=median.reindex(anchor).to_numpy()
                    result.append(raw.assign(symbol=symbol, oi=float("nan")).drop(
                        columns=["quote_volume","volume","actual"]))
    return result


def load_panel():
    from .features import build

    end = pd.Timestamp.now(tz="UTC").floor("5min")
    start = end - pd.Timedelta(days=8)
    frames = []
    sources = []
    errors = []
    try:
        import redis
        try:
            frames = _redis_bars(start, end)
            if frames:
                sources.append("Redis history 5m")
        except (redis.RedisError, OSError) as exc:
            errors.append(f"Redis: {type(exc).__name__}")
    except ImportError:
        errors.append("Redis no instalado")
    snapshot = ROOT/"reports/market_flow_v2/latest.csv"
    disk = os.environ.get("MARKET_FLOW_V2_READ_DISK") == "1" or (not frames and not snapshot.is_file())
    databases = ["runner_precursor_pilot_v1", "pre_reaction_context_v1"] if disk else []
    for name in databases:
        path = ROOT / "reports/reaction_lab" / (name + ".sqlite3")
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
                cols = {r[1] for r in db.execute("pragma table_info(candles)")}
                optional = [col if col in cols else "NULL AS "+col
                            for col in ["quote_volume","trades","taker_buy_quote"]]
                sql = ("SELECT symbol,open_ts,open,high,low,close,volume," +
                       ",".join(optional) + " FROM candles c WHERE timeframe='1m' "
                       "AND open_ts>=? AND open_ts<?")
                conflict_cols = {r[1] for r in db.execute("pragma table_info(conflicts)")}
                if {"symbol","timeframe","open_ts"} <= conflict_cols:
                    sql += (" AND NOT EXISTS (SELECT 1 FROM conflicts x WHERE x.symbol=c.symbol "
                            "AND x.timeframe=c.timeframe AND x.open_ts=c.open_ts)")
                raw = pd.read_sql_query(sql, db, params=(start.value//10**6,end.value//10**6))
            raw["ts"] = pd.to_datetime(raw.open_ts, unit="ms", utc=True)
            bars = _aggregate(raw.rename(columns={"quote_volume":"quote","taker_buy_quote":"buy"}),
                              1, start, end)
            if len(bars):
                frames.append(bars)
                sources.append(path.name)
        except (sqlite3.Error, pd.errors.DatabaseError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")

    cache = os.environ.get("MARKET_FLOW_V2_ARCHIVE_CACHE")
    manifest = os.environ.get("MARKET_FLOW_V2_MANIFEST_5M")
    if disk and cache and manifest:
        from engine.live.data.market_flow_history_v13 import load_symbol
        records = json.loads(Path(manifest).read_text())["symbols"]
        for record in records:
            files = []
            for entry in record["files"]:
                period = pd.Timestamp(entry["period"], tz="UTC")
                span = pd.offsets.MonthBegin(1) if len(entry["period"]) == 7 else pd.Timedelta(days=1)
                if period < end and period + span > start:
                    files.append(entry)
            raw, issues = load_symbol(Path(cache), dict(record, files=files), "5m")
            errors.extend(str(item) for item in issues)
            if raw.empty:
                continue
            raw = raw.rename(columns={"quote_volume":"quote","taker_quote":"buy"})
            raw["ts"] = pd.to_datetime(raw.index, unit="ms", utc=True)
            raw = raw.loc[(raw.ts > start) & (raw.ts <= end)].copy()
            if len(raw):
                frames.append(raw.assign(symbol=record["symbol"], proxy=False, oi=float("nan")))
        sources.append("archivos Binance 5m verificados")
    for minutes in ([5,1] if disk else []):
        for path in sorted((ROOT/"data/chart_cache").glob(f"*_{minutes}m.csv")):
            try:
                chunks = []
                for raw in pd.read_csv(path, chunksize=100000):
                    raw["ts"] = pd.to_datetime(raw.timestamp, utc=True, errors="coerce")
                    chunk = raw.loc[raw.ts.between(start,end)]
                    if len(chunk):
                        chunks.append(chunk)
                if not chunks:
                    continue
                raw = pd.concat(chunks, ignore_index=True)
                raw["symbol"] = path.name.split("_")[0]
                bars = _aggregate(raw, minutes, start, end)
                if len(bars):
                    frames.append(bars)
                    sources.append(path.name)
            except (OSError, ValueError, AttributeError) as exc:
                errors.append(f"{path.name}: {exc}")
    if frames:
        bars = pd.concat(frames, ignore_index=True).drop_duplicates(["symbol","ts"])
        source = ", ".join(sources)
        if bars.pop("proxy").any():
            source += " (incluye volumen USDT estimado como volumen base × cierre)"
        if bars.ts.max() > end - pd.Timedelta(hours=3):
            telemetry = ROOT/"reports/reaction_lab/telemetry_v1.sqlite3"
            if telemetry.is_file():
                try:
                    with closing(sqlite3.connect(telemetry.as_uri()+"?mode=ro", uri=True)) as db:
                        oi = pd.read_sql_query(
                            "SELECT symbol, received_ms, json_extract(features_json,'$.oi_contracts') oi "
                            "FROM snapshots WHERE received_ms BETWEEN ? AND ? AND observed_ms<=received_ms",
                            db, params=((start-pd.Timedelta(minutes=15)).value//10**6,end.value//10**6))
                    oi["oi"] = pd.to_numeric(oi.oi, errors="coerce")
                    oi = oi.dropna(subset=["oi"])
                    if len(oi):
                        oi["ts"] = pd.to_datetime(oi.received_ms, unit="ms", utc=True)
                        bars = pd.merge_asof(bars.drop(columns="oi").sort_values("ts"),
                                             oi[["symbol","ts","oi"]].sort_values("ts"),
                                             by="symbol", on="ts", direction="backward",
                                             tolerance=pd.Timedelta(minutes=15))
                        source += ", OI telemetry_v1 por recepción"
                except (sqlite3.Error, pd.errors.DatabaseError) as exc:
                    errors.append(str(exc))
            universe=Path(os.getenv("MARKET_FLOW_V2_UNIVERSE",ROOT/"refs/market_intelligence_v1_symbols.txt"))
            n=len(set(universe.read_text().split())|{"BTCUSDT"})
            panel = build(bars.sort_values(["symbol","ts"]), min_symbols=max(2,int(np.ceil(.95*n))))
            source+=f" · universo {n} · mínimo 95 %"
            if not panel.empty and panel.loc[panel.ts.eq(panel.ts.max()),"rank_flow"].isna().all():
                source+=" · cobertura insuficiente"
            if "baseline_4h" in bars:
                source+=" · respaldo RVOL con 42 velas nativas cerradas"
            panel = panel.loc[panel.ts > end-pd.Timedelta(hours=3)].copy()
            panel.attrs["source"] = source + ("; " + "; ".join(errors) if errors else "")
            return panel
    path = ROOT/"reports/market_flow_v2/latest.csv"
    panel = pd.read_csv(path) if path.is_file() else pd.DataFrame()
    if len(panel):
        panel["ts"] = pd.to_datetime(panel.ts, utc=True)
        panel = panel.loc[panel.ts > panel.ts.max()-pd.Timedelta(hours=3)].copy()
    panel.attrs["source"] = "Histórico latest.csv" if path.is_file() else "Sin datos disponibles"
    if errors:
        panel.attrs["source"] += "; " + "; ".join(errors)
    return panel

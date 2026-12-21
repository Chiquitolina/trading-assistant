"""Enrich UTC bar closes with delayed Binance UM open interest."""
from urllib.parse import quote
import io
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd


def _daily(symbol, day, cache):
    name = f"{symbol}-metrics-{day:%Y-%m-%d}"
    path = cache / (name + ".zip")
    cached = path.exists()
    if cached:
        payload = path.read_bytes()
    else:
        url = f"https://data.binance.vision/data/futures/um/daily/metrics/{quote(symbol)}/{quote(name)}.zip"
        try:
            with urlopen(url, timeout=45) as response:
                payload = response.read()
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise
    with ZipFile(io.BytesIO(payload)) as archive:
        with archive.open(name + ".csv") as source:
            data = pd.read_csv(source, usecols=["create_time", "symbol", "sum_open_interest"])
    ts = pd.to_datetime(data.create_time, utc=True)
    oi = pd.to_numeric(data.sum_open_interest)
    if (data.empty or not data.symbol.eq(symbol).all() or not ts.dt.normalize().eq(day).all()
            or not np.isfinite(oi).all() or (oi < 0).any()):
        raise ValueError(f"Invalid metrics in {name}")
    result = pd.DataFrame({"available": ts + pd.Timedelta(minutes=5), "oi": oi}).drop_duplicates()
    if result.available.duplicated().any():
        raise ValueError(f"Conflicting timestamps in {name}")
    if not cached:
        with NamedTemporaryFile(dir=cache, delete=False) as tmp:
            tmp.write(payload)
        Path(tmp.name).replace(path)
    return result


def enrich(bars, cache):
    """Match observations aged 5–15 minutes inclusive at each exclusive close."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    out = bars.copy()
    out["ts"] = pd.to_datetime(out.ts, utc=True)
    if out[["symbol", "ts"]].isna().any().any():
        raise ValueError("Missing symbol or close timestamp")
    values = np.full(len(out), np.nan)
    for symbol, positions in out.groupby("symbol").indices.items():
        if not re.fullmatch(r"[\w]+", symbol):
            raise ValueError(f"Invalid symbol {symbol!r}")
        closes = out.iloc[positions][["ts"]].assign(position=positions).sort_values("ts")
        days = set((closes.ts - pd.Timedelta(minutes=15)).dt.normalize())
        days.update((closes.ts - pd.Timedelta(minutes=5)).dt.normalize())
        frames = [_daily(symbol, day, cache) for day in sorted(days)]
        frames = [frame for frame in frames if frame is not None]
        if frames:
            metrics = pd.concat(frames).sort_values("available")
            joined = pd.merge_asof(closes, metrics, left_on="ts", right_on="available",
                                   tolerance=pd.Timedelta(minutes=10), direction="backward")
            values[joined.position] = joined.oi
    out["oi"] = values
    return out

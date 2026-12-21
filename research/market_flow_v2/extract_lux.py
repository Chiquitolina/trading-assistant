"""Extrae activaciones causales LUX horizontal V2 desde ZIP mensuales Binance 5m."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import time

import pandas as pd

from engine.live.data.quant_features_lux_horizontal_v2 import scan, STEP


def extract(path):
    started = time.monotonic()
    f = pd.read_csv(path).sort_values('open_time')
    t = f.open_time
    if t.duplicated().any() or (t % 300000 != 0).any() or (f.close_time != t + 299999).any():
        raise ValueError(f'Intervalos inválidos: {path}')
    grouped = f.groupby((t // STEP + 1) * STEP)
    bars = grouped.agg(dict(open='first', high='max', low='min', close='last',
                            volume='sum', quote_volume='sum'))
    bars = bars.loc[grouped.size() == 6].rename_axis('close_ms').reset_index()
    _, events = scan(bars)
    symbol = path.name.split('-')[0]
    print(symbol, len(bars), len(events), round(time.monotonic() - started, 1), flush=True)
    return events.assign(symbol=symbol)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+')
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--workers', type=int, choices=range(1,9), default=3)
    args = parser.parse_args()
    if len({p.name.split('-')[0] for p in args.paths}) != len(args.paths):
        parser.error('Usar un solo archivo mensual por símbolo')
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        result = pd.concat(pool.map(extract, args.paths), ignore_index=True)
    result.to_csv(args.out, index=False)


if __name__ == '__main__':
    main()

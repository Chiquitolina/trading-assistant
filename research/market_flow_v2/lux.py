"""F10, retornos brutos tras rupturas alcistas de UQ_LUX_HORIZONTAL_V2.

events_path admite el directorio congelado de V2 con summary.json, o un CSV
exportado exclusivamente de esa versión con symbol,asof_ms,signal_ms (UTC en
milisegundos). asof_ms identifica la memoria previa y signal_ms el instante
de disponibilidad al cierre 30m. El CSV requiere procedencia verificada por el
operador. Cada símbolo cuenta una sola vez por cierre aunque cruce varios niveles.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def _events(path):
    path = Path(path)
    if path.is_file():
        return pd.read_csv(path, usecols=['symbol', 'asof_ms', 'signal_ms'])
    manifest = json.loads((path / 'summary.json').read_text())
    if manifest.get('version') != 'UQ_LUX_HORIZONTAL_V2' or manifest.get('phase') != 'COMPLETE':
        raise ValueError('Se requiere una corrida completa UQ_LUX_HORIZONTAL_V2')
    frames = []
    for symbol in manifest['symbols']:
        name = f'{symbol}_activations.csv.gz'
        source = path / name
        if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['hashes'][name]:
            raise ValueError(f'Hash incorrecto en {name}')
        frames.append(pd.read_csv(source, usecols=['asof_ms', 'signal_ms']).assign(symbol=symbol))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=['symbol','asof_ms','signal_ms'])


def evaluate(panel, events_path, top_n=1, horizons=(5, 15, 30, 60)):
    """Compara top_n vs resto entre rupturas con ranking disponible al cierre.

    Retornos simples, en fracción, desde close de señal hasta close exacto
    h minutos después. n_events incluye señales emparejadas antes de comprobar
    cobertura futura. n_returns cuenta retornos observados por grupo y plazo.
    """
    p = panel[['symbol', 'ts', 'rank_flow', 'close']].copy()
    p['ts'] = pd.to_datetime(p.ts, utc=True)
    if p.duplicated(['symbol','ts']).any():
        raise ValueError('Panel con símbolo/instante duplicado')
    events = _events(events_path)
    if events.isna().any().any() or not ((events.signal_ms - events.asof_ms == 1800000) & (events.signal_ms % 1800000 == 0)).all():
        raise ValueError('Timestamps incompatibles con la confirmación V2 de 30m')
    events['ts'] = pd.to_datetime(events.signal_ms, unit='ms', utc=True)
    keys = ['symbol', 'ts']
    matched = events[keys].drop_duplicates().merge(p, on=keys).dropna(subset=['rank_flow'])
    matched['group'] = np.where(matched.rank_flow <= top_n, 'top', 'rest')
    prices = p.set_index(keys).close
    rows = []
    for minutes in horizons:
        if minutes <= 0:
            raise ValueError('El horizonte debe ser positivo')
        end = matched.ts + pd.Timedelta(minutes=minutes)
        px = prices.reindex(pd.MultiIndex.from_arrays([matched.symbol, end])).to_numpy()
        returns = pd.Series(px / matched.close - 1).replace([np.inf,-np.inf], np.nan)
        for group in ('top', 'rest'):
            sample = returns[matched.group == group]
            rows.append(dict(horizon_min=minutes, group=group, n_events=len(sample),
                             n_returns=sample.count(), mean_return=sample.mean(),
                             median_return=sample.median(), win_rate=(sample.dropna()>0).mean()))
    return pd.DataFrame(rows)

"""Independent, unlevered first-touch replays on complete 1m OHLC windows."""
from dataclasses import dataclass
import numpy as np
import pandas as pd

MINUTE = 60_000
ID = ['symbol', 'pair_id', 'periodo', 'direction', 'close_ms', 'entry_ms']


@dataclass
class Paths:
    cases: pd.DataFrame
    excluded: pd.DataFrame
    levels: np.ndarray
    horizon: int
    target_minute: np.ndarray
    stop_minute: np.ndarray
    target_at_open: np.ndarray
    stop_at_open: np.ndarray
    stop_fill: np.ndarray


def levels_for(step):
    if step not in (0.25, 0.5, 1.0):
        raise ValueError('Paso de matriz inválido')
    return np.arange(1, round(5 / step) + 1) * step


def first_touches(window, direction, levels):
    """Indices are zero-based minute offsets. Horizon is a sentinel for no hit."""
    if direction not in ('LONG', 'SHORT'):
        raise ValueError('Dirección inválida')
    o, hi, lo, _ = window.T
    sign = 1 if direction == 'LONG' else -1
    p = o[0]
    # Work in price units. One ULP admits equality after binary float multiplication.
    target = p + sign * (p * levels / 100)
    stop = p - sign * (p * levels / 100)
    high_side = hi if sign == 1 else lo
    low_side = lo if sign == 1 else hi
    def first(prices, threshold, orient):
        hits = orient * prices[:, None] >= np.nextafter(orient * threshold, -np.inf)
        return np.where(hits.any(axis=0), hits.argmax(axis=0), len(o))
    t = first(high_side, target, sign)
    s = first(low_side, stop, -sign)
    op_t = o[np.minimum(t, len(o)-1)]
    op_s = o[np.minimum(s, len(o)-1)]
    t_open = (t < len(o)) & (sign * op_t >= np.nextafter(sign * target, -np.inf))
    s_open = (s < len(o)) & (-sign * op_s >= np.nextafter(-sign * stop, -np.inf))
    # Target is a resting limit credited at its level. Stop gaps fill at opening price.
    return t, s, t_open, s_open, np.where(s_open, op_s, stop)


def prepare(candidates, horizon, levels, load_grid, period_end, close_at=()):
    if any(h < 1 or h > horizon for h in close_at):
        raise ValueError("Cierre intermedio fuera de la ventana")
    if horizon < 1 or candidates.duplicated(['symbol','pair_id','close_ms']).any():
        raise ValueError('Horizonte inválido o señales duplicadas')
    kept, rejected = [], []
    metrics = [[] for _ in range(5)]
    for symbol, group in candidates.groupby('symbol', sort=False):
        grid, origin, valid = load_grid(symbol)
        for row in group[ID].itertuples(index=False):
            record = row._asdict()
            delta = row.entry_ms - origin
            if (not np.isfinite(delta) or delta % MINUTE or row.entry_ms < row.close_ms):
                reason = 'Entrada inválida'
            elif row.entry_ms + horizon * MINUTE > period_end[row.periodo]:
                reason = 'Horizonte fuera del período'
            else:
                i = int(delta // MINUTE)
                w = grid[max(i, 0):max(i, 0) + horizon, :4]
                if i < 0 or len(w) != horizon or not valid[i:i+horizon].all():
                    reason = 'Ventana 1m incompleta'
                else:
                    record.update({f'close_{h}':w[h-1,3] for h in close_at})
                    kept.append(dict(**record, entry_price=w[0, 0], horizon_close=w[-1, 3]))
                    for store, values in zip(metrics, first_touches(w, row.direction, levels)):
                        store.append(values)
                    continue
            rejected.append(dict(**record, motivo=reason))
    dtypes = [np.int32, np.int32, bool, bool, float]
    arrays = [np.asarray(v, dtype=t).reshape(-1,len(levels)) for v,t in zip(metrics,dtypes)]
    return Paths(pd.DataFrame(kept, columns=ID+['entry_price','horizon_close']+[f'close_{h}' for h in close_at]),
                 pd.DataFrame(rejected, columns=ID+['motivo']), levels, horizon, *arrays)


def execute(paths, ti, si, fee_bps, slip_bps, *, detail=False):
    t, s = paths.target_minute[:,ti], paths.stop_minute[:,si]
    h = paths.horizon
    tie = (t == s) & (t < h)
    ambiguous = tie & ~paths.target_at_open[:,ti] & ~paths.stop_at_open[:,si]
    tp = (t < s) | (tie & paths.target_at_open[:,ti])
    sl = (s < t) | (tie & ~tp)  # conservative ordering when both barriers touch
    p = paths.cases.entry_price.to_numpy(float)
    sign = np.where(paths.cases.direction.eq('LONG'), 1, -1)
    target_price = p + sign * p * paths.levels[ti] / 100
    exit_price = np.where(tp, target_price, np.where(sl, paths.stop_fill[:,si],
                                                      paths.cases.horizon_close.to_numpy(float)))
    ratio = exit_price/p
    gross = 100 * sign * (ratio - 1)
    # bps of traded notional on entry and exit; slippage is an estimated cash cost.
    cost = (fee_bps + slip_bps) * (1 + ratio) / 100
    net = gross - cost
    if detail:
        out = paths.cases[ID+['entry_price']].copy()
        out['exit_price'] = exit_price
        out['resultado'] = np.select([ambiguous,tp,sl],['SL ambiguo','TP','SL'], default='Tiempo')
        out['bruto_pct'], out['coste_pct'], out['neto_pct'] = gross, cost, net
        offset = np.minimum(np.minimum(t,s),h-1)
        out['exit_bar_open_ms'] = out.entry_ms + offset * MINUTE
        out['capital_libre_ms'] = out.exit_bar_open_ms + MINUTE
        return out
    return {'TP_pct':paths.levels[ti], 'SL_pct':-paths.levels[si], 'casos':len(net),
            'TP':int(tp.sum()), 'SL':int(sl.sum()), 'tiempo':int((~(tp|sl)).sum()),
            'ambiguos_en_SL':int(ambiguous.sum()), 'positivos_pct':100*(net>0).mean(),
            'media_bruta_pct':gross.mean(), 'media_neta_pct':net.mean()}


def sequential(detail):
    """One position across the universe; release after exit minute; ties are lexical."""
    ordered = detail.sort_values(['entry_ms','symbol','pair_id'])
    free_at = -1
    capital = 1.
    used = []
    for row in ordered.itertuples():
        take = row.entry_ms >= free_at and capital > 0
        used.append(take)
        if take:
            free_at = row.capital_libre_ms
            capital *= max(0., 1. + row.neto_pct / 100)
    taken = pd.Series(used, index=ordered.index, dtype=bool).reindex(detail.index)
    return taken, 100*(capital-1)

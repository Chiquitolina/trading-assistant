"""Chronological spot-notional portfolio simulation over a frozen signal universe."""
from heapq import heapify, heappush, heappop
from hashlib import blake2b

import numpy as np
import pandas as pd

ORDERS = ('Símbolo A-Z', 'Símbolo Z-A', 'Sorteo fijo 42')


def entry_orders(cases, policies):
    """Only PRE identities participate in resolving an equal entry timestamp."""
    identities = ['entry_ms', 'symbol', 'pair_id']
    base = cases[identities].reset_index(drop=True).copy()
    if base.duplicated().any():
        raise ValueError('Señales duplicadas en la simulación.')
    result = {}
    for name in policies:
        if name not in ORDERS:
            raise ValueError('Desempate desconocido')
        if name == ORDERS[2]:
            base['prioridad'] = [blake2b(f'42|{t}|{s}|{p}'.encode(),digest_size=8).hexdigest()
                                 for t,s,p in base[identities].itertuples(index=False,name=None)]
            ordered = base.sort_values(['entry_ms','prioridad','symbol','pair_id'])
        else:
            ordered = base.sort_values(identities, ascending=[True,name==ORDERS[0],True])
        result[name] = ordered.index.to_numpy()
    return result


class Executions:
    def __init__(self, trades):
        self.entry = trades.entry_ms.to_numpy(dtype=np.int64)
        self.release = trades.capital_libre_ms.to_numpy(dtype=np.int64)
        self.symbol = trades.symbol.to_numpy()
        self.net = trades.neto_pct.to_numpy(dtype=float)
        self.reasons = trades.resultado.to_numpy()
        if (self.release <= self.entry).any() or not np.isfinite(self.net).all():
            raise ValueError('Salida o retorno inválido.')

    def account(self, order, capacity, unique_symbol=False, detail=False):
        if capacity < 1:
            raise ValueError('Se necesita al menos una posición.')
        # Each sleeve starts with 100/K, reinvests its own settled capital,
        # and is used again in order of availability. No leverage or future fills.
        cash = [100./capacity for _ in range(capacity)]
        available = [(-1, i) for i in range(capacity)]
        heapify(available)
        pending = []
        active = {}
        equity = peak = 100.
        dd = 0.
        taken, by_capacity, by_symbol, max_active = [], 0, 0, 0
        ledger = [] if detail else None

        def settle(until):
            nonlocal equity, peak, dd
            while pending and pending[0][0] <= until:
                stamp = pending[0][0]
                while pending and pending[0][0] == stamp:
                    _, slot, idx, pnl = heappop(pending)
                    symbol = self.symbol[idx]
                    active[symbol] -= 1
                    cash[slot] = max(0., cash[slot] + pnl)
                    equity += pnl
                    if cash[slot] > 0:
                        heappush(available, (stamp,slot))
                peak = max(peak,equity)
                dd = max(dd,100 * (1 - equity/peak))

        for idx in order:
            stamp = self.entry[idx]
            settle(stamp)
            symbol = self.symbol[idx]
            slot, stake, pnl = None, 0., 0.
            if unique_symbol and active.get(symbol, 0):
                by_symbol += 1
                state = 'Símbolo ocupado'
            elif not available:
                by_capacity += 1
                state = 'Sin cupo o saldo'
            else:
                _,slot = heappop(available)
                stake = cash[slot]
                pnl = stake * max(-1., self.net[idx]/100)
                heappush(pending,(self.release[idx],slot,idx,pnl))
                taken.append(idx)
                active[symbol] = active.get(symbol,0) + 1
                max_active = max(max_active,len(pending))
                state = 'Ejecutada'
            if detail:
                ledger.append((idx,state,slot+1 if slot is not None else None,stake,pnl))
        settle(np.iinfo(np.int64).max)
        ix = np.array(taken,dtype=int)
        ret, reasons = self.net[ix], self.reasons[ix]
        metrics = dict(senales=len(order), operaciones=len(ix), sin_cupo=by_capacity,
                       simbolo_ocupado=by_symbol, pico_posiciones=max_active,
                       retorno_cuenta_pct=equity-100, drawdown_cierres_pct=dd,
                       retorno_medio_operacion_pct=ret.mean() if len(ix) else np.nan,
                       positivos_pct=100*(ret>0).mean() if len(ix) else np.nan,
                       TP=int((reasons=='TP').sum()), SL=int(np.isin(reasons,['SL','SL ambiguo']).sum()),
                       ambiguos=int((reasons=='SL ambiguo').sum()), tiempo=int((reasons=='Tiempo').sum()))
        if detail:
            ledger = pd.DataFrame(ledger,columns=['orden_original','decision','cupo','capital_asignado','aporte_neto']).set_index('orden_original')
        return metrics,ledger


def at_horizon(paths, horizon):
    from dataclasses import replace
    if horizon == paths.horizon:
        return paths
    if horizon < 1 or horizon > paths.horizon:
        raise ValueError('Horizonte fuera de la ventana')
    cases = paths.cases.assign(horizon_close=paths.cases[f'close_{horizon}'])
    return replace(paths, cases=cases, horizon=horizon,
                   target_minute=np.minimum(paths.target_minute,horizon),
                   stop_minute=np.minimum(paths.stop_minute,horizon),
                   target_at_open=paths.target_at_open & (paths.target_minute<horizon),
                   stop_at_open=paths.stop_at_open & (paths.stop_minute<horizon))


def scenario_grid(paths, horizons, targets, stops, capacities, policies, restrictions, fee, slip):
    from engine.live.data.quant_features_tp_sl_v163 import execute
    orders = entry_orders(paths.cases, policies)
    levels = paths.levels.tolist()
    rows = []
    for h in horizons:
        window = at_horizon(paths,h)
        for tp in targets:
            for sl in stops:
                trades = execute(window, levels.index(tp),levels.index(sl),fee,slip,detail=True)
                fills = Executions(trades)
                for k in capacities:
                    for name, order in orders.items():
                        for unique in restrictions:
                            metrics,_ = fills.account(order,k,unique)
                            rows.append(dict(exit_min=h,tp_pct=tp,sl_pct=-sl,posiciones=k,
                                             desempate=name,unica_por_simbolo=unique,**metrics))
    return pd.DataFrame(rows)

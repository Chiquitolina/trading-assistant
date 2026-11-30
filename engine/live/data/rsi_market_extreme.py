"""V3.5: read-only archived close study, NOT an OHLC execution backtest."""
from dataclasses import dataclass
import math
import numpy as np
from engine.live.data.rsi_market_core import PERIODS
from engine.live.data.rsi_market_replay import decode

STEP = 60_000
HORIZONS = (1, 2, 3, 5, 10, 15, 30)
TARGETS = (.1, .2, .3, .5, 1.)
HIGH_GRID = (90, 92, 94, 95, 96, 97, 98, 99)
LOW_GRID = (10, 8, 6, 5, 4, 3, 2, 1)
MAX_MINUTES = 7 * 1440
MAX_SYMBOLS = 400
MAX_EPISODES = 20_000
PRE = 60
# Shared strings: avoid allocating dozens of identical keys for each episode.
FIELDS = {h: (f"return_{h}", f"mfe_close_{h}", f"mae_close_{h}",
              tuple((t, f"hit_{h}_{t:g}", f"time_{h}_{t:g}") for t in TARGETS)) for h in HORIZONS}

@dataclass
class ArchiveData:
    start: int
    end: int
    origin: int
    period: int
    series: dict
    generated: np.ndarray
    snapshots: int
    valid_rows: int
    expected_rows: int

    def index(self, ts):
        return (ts - self.origin) // STEP


def load(conn, start, end, period=6, symbol=''):
    """One SQL cursor, bounded memory, inclusive close range, 60m preceding context."""
    if (period not in PERIODS or start % STEP or end % STEP or end < start
            or (end-start)//STEP+1 > MAX_MINUTES):
        raise ValueError('Rango inválido: máximo 7 días de cierres alineados a 1m')
    origin = start - PRE * STEP
    n = (end-origin)//STEP + 1
    data = ArchiveData(start, end, origin, period, {}, np.full(n, -1, dtype=np.int64), 0, 0, 0)
    for ts, blob in conn.execute('SELECT close_ms,payload FROM snapshots WHERE tf=? AND close_ms BETWEEN ? AND ? ORDER BY close_ms', ('1m', origin, end)):
        s = decode('1m', ts, blob)
        i = data.index(ts)
        generated = s.get('generated_ms')
        if isinstance(generated, int) and generated >= ts:
            data.generated[i] = generated
        if ts >= start:
            data.snapshots += 1
            data.expected_rows += int(s['expected'])
        for row in s['rows']:
            name = row['symbol']
            if name not in data.series:
                if len(data.series) >= MAX_SYMBOLS:
                    raise ValueError('Más de 400 símbolos históricos; reducí el rango')
                data.series[name] = (np.full(n, np.nan), np.full(n, np.nan))
            prices, rsis = data.series[name]
            p, r = row.get('price'), row.get(f'rsi_{period}')
            if isinstance(p, (int, float)) and math.isfinite(p) and p > 0:
                prices[i] = p
            if isinstance(r, (int, float)) and math.isfinite(r) and 0 <= r <= 100:
                rsis[i] = r
            if ts >= start and np.isfinite(prices[i]) and np.isfinite(rsis[i]):
                data.valid_rows += 1
    if symbol:
        data.series = {s:v for s,v in data.series.items() if s == symbol.upper()}
    return data


def episodes(data, side, threshold):
    """First observed entry per contiguous extreme run. No entry invented after a gap."""
    if side not in ('LONG', 'SHORT') or not 0 <= threshold <= 100:
        raise ValueError('Umbral o dirección inválido')
    events, censored = [], 0
    first = data.index(data.start)
    for symbol, (p, r) in data.series.items():
        valid = np.isfinite(r) & np.isfinite(p)
        extreme = valid & ((r >= threshold) if side == 'SHORT' else (r <= threshold))
        prev_extreme = np.r_[False, extreme[:-1]]
        prev_valid = np.r_[False, valid[:-1]]
        starts = np.flatnonzero(extreme & ~prev_extreme)
        for i in starts:
            if i < first:
                # Episode already in progress at the selected boundary; never count as a new signal.
                continue
            if not prev_valid[i]:
                censored += 1
                continue
            ts = data.origin + int(i)*STEP
            events.append(dict(event_id=f'{symbol}:{data.period}:{side}:{threshold}:{ts}', symbol=symbol,
                               side=side, threshold=threshold, close_ms=ts, rsi=float(r[i]), price=float(p[i])))
    return sorted(events, key=lambda e:(e['close_ms'],e['symbol'],e['side'])), censored


def returns(data, event, index, horizon):
    """Contiguous sampled close returns only, from specified index. No bridging gaps."""
    p = data.series[event['symbol']][0]
    if index < 0 or index >= len(p) or not np.isfinite(p[index]):
        return np.array([], dtype=float)
    segment = p[index+1:index+1+horizon]
    bad = np.flatnonzero(~np.isfinite(segment))
    if len(bad): segment = segment[:bad[0]]
    direction = 1 if event['side']=='LONG' else -1
    return direction * (segment/p[index]-1)*100


def describe(data, events):
    if len(events)>MAX_EPISODES:
        raise ValueError(f'{len(events):,} episodios superan el límite de {MAX_EPISODES:,}; acotá fechas, símbolo o umbrales. No se trunca la muestra.')
    rows=[]
    for e in events:
        r=returns(data,e,data.index(e['close_ms']),max(HORIZONS))
        row=dict(e, available_post=len(r))
        first_hit={t:np.flatnonzero(r>=t-1e-10) for t in TARGETS}
        for h,(ret,mfe,mae,targets) in FIELDS.items():
            v=r[:h]; complete=len(v)==h
            row[ret]=float(v[-1]) if complete else None
            row[mfe]=max(0.,float(v.max())) if complete else None
            row[mae]=max(0.,-float(v.min())) if complete else None
            for target,hit_key,time_key in targets:
                hit=first_hit[target]; reached=bool(len(hit) and hit[0]<h)
                row[hit_key]=reached if complete else None
                row[time_key]=int(hit[0])+1 if complete and reached else None
        rows.append(row)
    return rows


def statistics(rows, horizon, target):
    if horizon not in HORIZONS or target not in TARGETS:
        raise ValueError('Horizonte/objetivo inválido')
    complete=[r for r in rows if r[f'return_{horizon}'] is not None]
    hits=[r for r in complete if r[f'hit_{horizon}_{target:g}']]
    def avg(key, group):
        return float(np.mean([r[key] for r in group])) if group else None
    n=len(complete)
    return dict(episodes=len(rows), complete=n, censored=len(rows)-n, hits=len(hits),
                hit_pct=100*len(hits)/n if n else None,
                positive_pct=100*sum(r[f'return_{horizon}']>0 for r in complete)/n if n else None,
                mean_return=avg(f'return_{horizon}',complete),
                mean_mfe_close=avg(f'mfe_close_{horizon}',complete), mean_mae_close=avg(f'mae_close_{horizon}',complete),
                mean_time_to_hit=avg(f'time_{horizon}_{target:g}',hits))


def threshold_grid(data, horizon, target, low=3, high=95):
    result=[]
    for side, thresholds in [('SHORT',sorted(set(HIGH_GRID+(high,)))),('LONG',sorted(set(LOW_GRID+(low,)),reverse=True))]:
        for threshold in thresholds:
            ev, unknown=episodes(data,side,threshold)
            # Only compute the selected horizon; no repeated construction of wide datasets.
            key=f'{horizon}_{target:g}'
            rows=[]
            for e in ev:
                v=returns(data,e,data.index(e['close_ms']),horizon)
                if len(v)!=horizon: continue
                hits=np.flatnonzero(v>=target-1e-10)
                rows.append({f'return_{horizon}':float(v[-1]),f'mfe_close_{horizon}':max(0.,float(v.max())),
                             f'mae_close_{horizon}':max(0.,-float(v.min())),f'hit_{key}':bool(len(hits)),
                             f'time_{key}':int(hits[0])+1 if len(hits) else None})
            summary=statistics(rows,horizon,target)
            summary.update(episodes=len(ev),censored=len(ev)-len(rows),unknown_start=unknown,side=side,threshold=threshold)
            result.append(summary)
    return result


def simulate(data, events, horizon=5, tp=.3, sl=.5, cost=.12, initial=1000.):
    """One slot; signal t, proxy fill at t+1 close if final revision generated strictly before it.
    Exit at first *observed close* crossing TP/SL, or time stop. No intrabar fills.
    Missing exit path stops simulation, not retrospectively selecting another trade.
    """
    if horizon not in HORIZONS or not all(math.isfinite(x) for x in (tp,sl,cost,initial)) or tp<=0 or sl<=0 or cost<0 or initial<=0:
        raise ValueError('Parámetros de simulación inválidos')
    trades=[]; equity=peak=initial; drawdown=0.; busy=-1; skipped=missed=0; unresolved=None; processed=0
    for e in sorted(events,key=lambda x:(x['close_ms'],x['symbol'],x['side'])):
        processed+=1
        i=data.index(e['close_ms']); entry=i+1
        if e['close_ms'] <= busy:
            skipped+=1; continue
        if entry>=len(data.generated) or data.generated[i]<e['close_ms'] or data.generated[i]>=e['close_ms']+STEP:
            missed+=1; continue
        # Reserve the selected slot until the attempted fill even if price is missing.
        # Do not choose another simultaneous signal using knowledge of its future fill.
        busy=e['close_ms']+STEP
        p=data.series[e['symbol']][0]
        if not np.isfinite(p[entry]):
            missed+=1; continue
        # No use of future outcome to pick an event. If its path becomes unknown, stop.
        path=returns(data,e,entry,horizon)
        hit=np.flatnonzero((path>=tp-1e-10)|(path<=-sl+1e-10))
        if len(hit):
            j=int(hit[0]); reason='TP_CLOSE' if path[j]>=tp-1e-10 else 'SL_CLOSE'
        elif len(path)==horizon:
            j=horizon-1; reason='TIME'
        else:
            unresolved=dict(e,entry_ms=data.origin+entry*STEP,entry_price=float(p[entry]),available_post=len(path))
            break
        gross=float(path[j]); net=gross-cost
        busy=data.origin+(entry+j+1)*STEP
        equity=max(0.,equity*(1+net/100)); peak=max(peak,equity); drawdown=max(drawdown,100*(peak-equity)/peak)
        trades.append(dict(e,entry_ms=data.origin+entry*STEP,entry_price=float(p[entry]),exit_ms=busy,
                           exit_price=float(p[entry+j+1]),reason=reason,gross_pct=gross,net_pct=net,equity=equity))
        if equity<=0: break
    wins=sum(t['net_pct']>0 for t in trades)
    return dict(trades=trades,equity=equity,initial=initial,net_pct=100*(equity/initial-1),max_realized_dd_pct=drawdown,
                wins=wins,skipped_busy=skipped,missed_entry=missed,unresolved=unresolved,
                not_evaluated=len(events)-processed)


def inspector(data, event, pre=30, post=30):
    if not 0<=pre<=PRE or not 0<=post<=max(HORIZONS): raise ValueError('Ventana inválida')
    p,r=data.series[event['symbol']]; i=data.index(event['close_ms'])
    return [dict(close_ms=data.origin+j*STEP,price=float(p[j]) if np.isfinite(p[j]) else None,
                 rsi=float(r[j]) if np.isfinite(r[j]) else None)
            for j in range(max(0,i-pre),min(len(p),i+post+1))]

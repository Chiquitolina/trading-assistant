"""Read-only radar of confirmed LUX V2 30m horizontal memory. No orders."""
import argparse
from collections import deque
import fcntl
import json
import math
from pathlib import Path
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd

from engine.live.data import quant_features_lux_horizontal_v1 as v1
from engine.live.data import quant_features_lux_horizontal_v2 as v2
from engine.live.data import quant_features_lux_horizontal_v32 as v32

VERSION = 'UQ_LUX_HORIZONTAL_LIVE_V1'
ROOT = Path('reports/quant_features_v1')
STEP = v1.STEP
TTL = v2.TTL
QUOTE_MAX_AGE = 60_000
DAY = 86_400_000
SOURCES = ('V2', 'SHORT_V1')


def now_ms():
    return time.time_ns() // 1_000_000


def closed_cut(t):
    # Allow a few seconds for exchange publication after the boundary.
    return ((t - 5000) // STEP) * STEP


def readj(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def writej(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    tmp.replace(path)


def engines(modes):
    h = {'runner': v32.hashfile(__file__), 'V1': v32.hashfile(v1.__file__), 'V2': v32.hashfile(v2.__file__)}
    if 'SHORT_V1' in modes:
        from engine.live.data import quant_features_lux_short_v1 as short
        h['SHORT_V1'] = v32.hashfile(short.__file__)
    return h


def empty_state(symbol, modes, hashes, origin):
    return dict(version=VERSION, symbol=symbol, hashes=hashes, origin=origin,
                last_ms=None, segment_ms=None, bars=[], maps={k: [] for k in modes})


def advance(state, incoming):
    """Incremental equivalent of V2.scan + memory_at; only closed, ordered bars."""
    new = v1.validate(incoming)
    last = state['last_ms']
    if last is not None and int(new.close_ms.iloc[0]) <= last:
        raise ValueError('Overlapping or backward bars')
    old = pd.DataFrame(state['bars'], columns=v1.COLS)
    f = new if old.empty else v1.validate(pd.concat([old, new], ignore_index=True))
    begin = 0
    seg = state['segment_ms']
    maps = {m: {v2._key(z['center']): dict(z, families=set(z['families']), anchors=set(z['anchors']))
                for z in levels} for m, levels in state['maps'].items()}
    snapshots = {'V2': v2.snapshot}
    if 'SHORT_V1' in maps:
        from engine.live.data import quant_features_lux_short_v1 as short
        snapshots['SHORT_V1'] = short.snapshot
    for i in range(len(old), len(f)):
        t = int(f.close_ms.iloc[i])
        if seg is None or (i and t-int(f.close_ms.iloc[i-1]) != STEP):
            seg, begin = t, i
            maps = {m: {} for m in maps}
        x = f.iloc[max(begin, i-335):i+1]
        for mode, mem in maps.items():
            mem = maps[mode] = {k:z for k,z in mem.items() if t-z['last_seen_ms'] <= TTL}
            for a in snapshots[mode](x):
                if int(a['known_ms']) > t:
                    raise ValueError('Noncausal horizontal')
                k = v2._key(a['center'])
                if k not in mem:
                    mem[k] = dict(memory_id=f'{seg}:{t}:{k:.15g}', center=float(a['center']),
                                  low=float(a['low']), high=float(a['high']), first_seen_ms=t,
                                  last_seen_ms=t, families=set(), anchors=set())
                z = mem[k]
                z['last_seen_ms'] = t
                z['families'].add(a['family'])
                z['anchors'].update(int(a0) for a0 in (json.loads(a['anchor_times']) if mode == 'V2' else a['anchors']))
    tail = f.iloc[max(begin, len(f)-336):]
    return dict(state, last_ms=int(f.close_ms.iloc[-1]), segment_ms=seg,
                bars=[[int(r[0]), *map(float, r[1:])] for r in tail.itertuples(index=False, name=None)],
                maps={m: [dict(z, families=sorted(z['families']), anchors=sorted(z['anchors']))
                          for z in mem.values()] for m, mem in maps.items()})


def position(price, z):
    if price < z['low']:
        return 'ARRIBA', 100*(z['low']/price-1)
    if price > z['high']:
        return 'ABAJO', 100*(1-z['high']/price)
    return 'EN_BANDA', 0.0


def nearest(state, price, quote_ms, history):
    """One nearest level below/above/inside per source; history uses the SAME band."""
    rows = []
    prev = next(((t,p) for t,p in reversed(history) if 30_000 <= quote_ms-t <= 90_000), None)
    for mode, levels in state['maps'].items():
        best = {}
        counts = {}
        for z in levels:
            side, dist = position(price, z)
            counts[side] = counts.get(side, 0)+1
            key = (dist, abs(z['center']/price-1), z['first_seen_ms'], z['center'])
            if side not in best or key < best[side][0]:
                best[side] = (key,z)
        for side,(key,z) in best.items():
            dist = key[0]
            movement = 'SIN_HISTORIA'
            delta = None
            if side == 'EN_BANDA':
                movement = 'EN_BANDA'
            elif prev is not None and z['first_seen_ms'] <= prev[0]:
                oldside, olddist = position(prev[1], z)
                if oldside != side:
                    movement = 'CAMBIO_DE_LADO'
                else:
                    delta = olddist-dist
                    movement = 'ACERCÁNDOSE' if delta > .01 else ('ALEJÁNDOSE' if delta < -.01 else 'ESTABLE')
            rows.append(dict(symbol=state['symbol'], source=mode, side=side, distance_pct=dist, price=price,
                             quote_ms=quote_ms, structure_ms=state['last_ms'], count_side=counts[side],
                             memory_id=z['memory_id'], center=z['center'], low=z['low'], high=z['high'],
                             first_seen_ms=z['first_seen_ms'], last_seen_ms=z['last_seen_ms'],
                             families=' | '.join(z['families']), anchors=len(z['anchors']),
                             movement=movement, delta_pct=delta))
    return rows


class PublicAPI:
    """Shared pause after 429/418/451; serial public calls, no credentials."""
    def __init__(self):
        self.lock = threading.Lock()
        self.resume_at = 0.0

    def get(self, endpoint, params=None):
        with self.lock:
            if time.monotonic() < self.resume_at:
                raise RuntimeError('Public API cooling down')
            url = 'https://fapi.binance.com' + endpoint
            if params:
                url += '?' + urlencode(params)
            try:
                with urlopen(Request(url, headers={'User-Agent':'UQ-LUX-Live/1.0'}), timeout=15) as r:
                    return json.load(r)
            except HTTPError as e:
                if e.code in (418,429,451):
                    try:
                        delay = int(e.headers.get('Retry-After', '0'))
                    except (TypeError,ValueError):
                        delay = 0
                    self.resume_at = time.monotonic()+max(delay, 900 if e.code in (418,451) else 120)
                raise

    def bars(self, symbol, start, end):
        cursor = start
        rows = []
        while cursor < end:
            raw = self.get('/fapi/v1/klines', dict(symbol=symbol, interval='30m', startTime=cursor,
                           endTime=end-1, limit=min(499, (end-cursor)//STEP)))
            if not isinstance(raw, list) or not raw:
                raise ValueError('Missing candles')
            for k in raw:
                o,c = int(k[0]),int(k[6])+1
                if c != o+STEP or not cursor <= o < end or c > end:
                    raise ValueError('Unexpected candle boundary')
                rows.append([c,*map(float,k[1:6]),float(k[7])])
            nxt = int(raw[-1][0])+STEP
            if nxt <= cursor:
                raise ValueError('No progress')
            cursor = nxt
            time.sleep(.45)
        f = v1.validate(pd.DataFrame(rows, columns=v1.COLS))
        require_contiguous(f,start,end)
        return f

    def prices(self, universe, t=None):
        raw = self.get('/fapi/v2/ticker/price')
        t = now_ms() if t is None else t
        if not isinstance(raw,list):
            raise ValueError('Invalid ticker payload')
        result = {}
        for q in raw:
            s = q.get('symbol')
            if s not in universe:
                continue
            try:
                p,qt = float(q['price']),int(q['time'])
                if math.isfinite(p) and p>0 and -5000 <= t-qt <= QUOTE_MAX_AGE:
                    result[s] = (qt,p)
            except (KeyError,TypeError,ValueError):
                continue
        return result


def require_contiguous(f, start, end):
    if not v32.coverage(f,start,end)['full']:
        raise ValueError('Incomplete contiguous 30m coverage')


def checked_bars(path, digest):
    if v32.hashfile(path) != digest:
        raise ValueError('Historical seed SHA256 mismatch: '+str(path))
    return v1.validate(pd.read_csv(path, float_precision='round_trip'))


class Seed:
    def __init__(self, base, holdout):
        self.base, self.holdout = Path(base),Path(holdout)
        p = self.base/'summary.json'
        self.meta = readj(p) if p.exists() else None
        self.parent_hash = v32.hashfile(p) if p.exists() else None
        if self.meta and self.meta.get('phase') != 'COMPLETE':
            raise ValueError('Seed parent not COMPLETE')

    def get(self, symbol, cut):
        name = symbol+'_bars.csv.gz'
        if not self.meta or name not in self.meta['hashes']:
            return None, 'warmup_14d_api'
        plan = self.meta['plan']
        start = plan['start_ms']-int(plan['warmup_days'])*DAY
        end = plan['end_ms']+2*DAY
        f = checked_bars(self.base/name,self.meta['hashes'][name])
        require_contiguous(f,start,end)
        source = 'v32_dec_11d'
        done = self.holdout/'replay_shards'/symbol/'done.json'
        if done.exists():
            d = readj(done)
            if d['plan']['parent_sha256'] != self.parent_hash:
                raise ValueError('Holdout parent mismatch')
            ext = checked_bars(self.holdout/'bars30'/name,d['bars_sha256'])
            require_contiguous(ext,start,d['plan']['cutoff_ms'])
            # Decimal CSV serialization can round the last bit. The base is authoritative.
            from numpy import allclose
            prefix = ext[ext.close_ms <= min(end,d['plan']['cutoff_ms'])]
            orig = f[f.close_ms <= min(end,d['plan']['cutoff_ms'])]
            if not prefix.close_ms.equals(orig.close_ms) or not allclose(prefix[v1.COLS[1:]],orig[v1.COLS[1:]],rtol=1e-12,atol=0):
                raise ValueError('Holdout historical prefix mismatch')
            if d['plan']['cutoff_ms'] > end:
                f = v1.validate(pd.concat([f,ext[ext.close_ms>end]],ignore_index=True))
                source += '+holdout'
        return f[f.close_ms<=cut].reset_index(drop=True),source


class Radar:
    def __init__(self, a):
        self.out = Path(a.out)
        self.out.mkdir(parents=True,exist_ok=True)
        self.state_dir = self.out/'state'
        self.state_dir.mkdir(exist_ok=True)
        self.lockfile = open(self.out/'worker.lock','a')
        fcntl.flock(self.lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.symbols = v32.universe(a.universe,a.symbols)
        self.modes = SOURCES if a.with_short else ('V2',)
        self.hashes = engines(self.modes)
        self.seed = Seed(a.seed_run,a.seed_holdout)
        self.api = PublicAPI()
        self.states, self.errors, self.retry = {},{},{}
        self.history = {s:deque(maxlen=50) for s in self.symbols}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.poll = a.poll
        for s in self.symbols:
            p = self.state_dir/(s+'.json')
            if p.exists():
                z = readj(p)
                if (z.get('version') != VERSION or z.get('symbol') != s or z.get('hashes') != self.hashes
                        or set(z.get('maps',{})) != set(self.modes)):
                    raise ValueError('Incompatible state; select a new --out: '+str(p))
                self.states[s] = z

    def refresh(self, s, cut):
        z = self.states.get(s)
        if z and z['last_ms'] == cut:
            return
        if z is None:
            f,origin = self.seed.get(s,cut)
            if f is None or f.empty:
                f = self.api.bars(s,cut-14*DAY,cut)
                origin = 'warmup_14d_api'
            z = advance(empty_state(s,self.modes,self.hashes,origin),f)
        if z['last_ms'] > cut:
            raise ValueError('State ahead of closed cutoff; check clock')
        if z['last_ms'] < cut:
            # Reuse audited holdout candles, if they span the missing region.
            # On routine bar updates, only the incremental API request is necessary.
            start = z['last_ms']
            if start < cut-STEP:
                f,_ = self.seed.get(s,cut)
                if f is not None:
                    f = f[f.close_ms>start]
                    if not f.empty:
                        require_contiguous(f,start,int(f.close_ms.iloc[-1]))
                        z = advance(z,f)
            if z['last_ms'] < cut:
                z = advance(z,self.api.bars(s,z['last_ms'],cut))
        writej(self.state_dir/(s+'.json'),z)
        with self.lock:
            self.states[s] = z
            self.errors.pop(s,None)
        self.retry.pop(s,None)

    def structure_loop(self):
        while not self.stop.is_set():
            for s in self.symbols:
                if self.stop.is_set():
                    return
                if time.monotonic() < self.retry.get(s,0):
                    continue
                cut = closed_cut(now_ms())
                try:
                    old = self.states.get(s)
                    if old and old['last_ms'] == cut:
                        continue
                    self.refresh(s,cut)
                    print('LUX LIVE 30M',s,'closed',v1.utc(cut),'levels',
                          sum(map(len,self.states[s]['maps'].values())),flush=True)
                except Exception as e:
                    with self.lock:
                        self.errors[s] = str(e)[:250]
                    self.retry[s] = time.monotonic()+180
                    print('LUX LIVE ERROR',s,str(e),flush=True)
            self.stop.wait(5)

    def publish(self):
        error = None
        try:
            prices = self.api.prices(set(self.symbols))
        except Exception as e:
            prices = {}
            error = str(e)[:250]
        t = now_ms()
        cut = closed_cut(t)
        with self.lock:
            states,errors = dict(self.states),dict(self.errors)
        statuses,rows = [],[]
        for s in self.symbols:
            z,quote = states.get(s),prices.get(s)
            hist = self.history[s]
            if quote:
                qt,p = quote
                if hist and qt < hist[-1][0]:
                    quote = None
                elif not hist or qt > hist[-1][0]:
                    hist.append((qt,p))
            structure_ok = bool(z and z['last_ms']==cut)
            if quote and quote[0] < cut:
                quote = None
            status = ('OK' if structure_ok and quote else 'ESTRUCTURA_PENDIENTE' if not structure_ok else 'SIN_COTIZACIÓN')
            if status=='OK':
                rows.extend(nearest(z,quote[1],quote[0],hist))
            statuses.append(dict(symbol=s,status=status,last_ms=z['last_ms'] if z else None,
                                 origin=z['origin'] if z else None, quote_ms=quote[0] if quote else None,
                                 error=errors.get(s)))
        rows.sort(key=lambda r:(r['distance_pct'],r['symbol'],r['source'],r['side']))
        writej(self.out/'snapshot.json',dict(version=VERSION,created_ms=t,cutoff_ms=cut,poll_seconds=self.poll,
                                          modes=list(self.modes),requested=len(self.symbols),ticker_error=error,
                                          statuses=statuses,rows=rows))

    def run(self):
        thread = threading.Thread(target=self.structure_loop,daemon=True)
        thread.start()
        print('LUX LIVE START',len(self.symbols),'symbols',self.modes,'out',self.out,flush=True)
        try:
            while True:
                self.publish()
                self.stop.wait(self.poll)
        except KeyboardInterrupt:
            self.stop.set()
            thread.join(timeout=20)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',default=str(ROOT/'lux_horizontal_live_v1'))
    p.add_argument('--universe',default=v32.DEFAULT_UNIVERSE)
    p.add_argument('--symbols',help='Comma-separated pilot; separate --out recommended')
    p.add_argument('--seed-run',default=str(ROOT/'lux_v32_dec_11d'))
    p.add_argument('--seed-holdout',default=str(ROOT/'lux_dec12_17_holdout'))
    p.add_argument('--with-short',action='store_true',help='Separate native SHORT V1 horizontal map')
    p.add_argument('--poll',type=int,default=10)
    a=p.parse_args()
    if a.poll < 10:
        p.error('--poll must be at least 10 seconds')
    Radar(a).run()


if __name__=='__main__':
    main()

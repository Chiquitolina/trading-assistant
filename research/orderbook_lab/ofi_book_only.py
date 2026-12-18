"""Offline BTCUSDT L2 information pilot. No execution or live service code."""
import argparse
from array import array
from collections import Counter
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import re

import numpy as np
import pandas as pd

S = 1_000_000_000
LOOKBACK = GRID = 5 * S
LATENCY = S // 2
HORIZON = 10 * S
MAX_QUOTE_AGE = S
MAX_DELAY = S
MAX_SILENCE = 2 * S
HOUR = 3600 * S


def receipt_ns(value):
    if isinstance(value, datetime):
        return int(value.timestamp()) * S
    return int(value)


def ofi(previous, current):
    """Best-level OFI (bid px, bid qty, ask px, ask qty)."""
    bp0, bq0, ap0, aq0 = previous
    bp, bq, ap, aq = current
    return ((bq if bp >= bp0 else 0.) - (bq0 if bp <= bp0 else 0.)
            - (aq if ap <= ap0 else 0.) + (aq0 if ap >= ap0 else 0.))


class HashReader(io.RawIOBase):
    def __init__(self, source):
        self.source = source
        self.sha = hashlib.sha256()

    def readable(self):
        return True

    def readinto(self, target):
        count = self.source.readinto(target)
        if count:
            self.sha.update(memoryview(target)[:count])
        return count


def raw_rows(paths, manifest):
    for path in paths:
        before = path.stat()
        count = 0
        first = last = None
        with path.open('rb') as source:
            hasher = HashReader(source)
            with io.BufferedReader(hasher) as buffered:
                with gzip.GzipFile(fileobj=buffered) as gz:
                    for count, line in enumerate(gz, 1):
                        try:
                            record = json.loads(line)
                            ns = int(record['recv_ns'])
                        except (ValueError, TypeError, KeyError) as exc:
                            raise ValueError(f'{path.name}:{count}: invalid record') from exc
                        first = ns if first is None else min(ns, first)
                        last = ns if last is None else max(ns, last)
                        yield record
                if buffered.read(1):
                    raise ValueError(f'{path.name}: unread compressed bytes')
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(f'{path.name}: file changed while reading')
        if not count:
            raise ValueError(f'{path.name}: empty gzip')
        manifest.append(dict(file=path.name, size=after.st_size, sha256=hasher.sha.hexdigest(),
                             records=count, first_recv_ns=first, last_recv_ns=last))


def replay(records, book_type, gap_type):
    """Use the repository Book contract. Each accepted diff is one observation."""
    stamp, mid, depth, cumulative, segment = (array('q'), array('d'), array('d'),
                                               array('d'), array('q'))
    totals = Counter()
    book = sid = previous = last_good = last_seen = None
    run = 0
    flow = 0.
    for r in records:
        totals['raw_rows'] += 1
        clock = int(r['recv_ns'])
        # Preserve actual recorded order. Do not backdate out-of-order receipts.
        if last_seen is not None and clock < last_seen:
            totals['receipt_regressions'] += 1
            clock = last_seen
        last_seen = clock
        kind = r['kind']
        if kind == 'snapshot':
            book, sid = book_type(r['data']), r['session']
            totals['snapshots'] += 1
            previous, last_good, flow = None, None, 0.
            continue
        if kind in ('gap', 'disconnect'):
            totals['explicit_breaks'] += 1
            book, sid, previous, last_good, flow = None, None, None, None, 0.
            continue
        update = r.get('data')
        if not isinstance(update, dict) or not {'b', 'a'}.issubset(update):
            totals['other_records'] += 1
            continue
        if book is None or sid != r.get('session'):
            totals['unbridged_updates'] += 1
            book, sid, previous, last_good, flow = None, None, None, None, 0.
            continue
        try:
            accepted = book.apply(update)
        except gap_type:
            totals['sequence_breaks'] += 1
            book, sid, previous, last_good, flow = None, None, None, None, 0.
            continue
        if not accepted or not book.ready:
            totals['not_accepted_or_unready'] += 1
            continue
        if not book.b or not book.a:
            totals['invalid_quotes'] += 1
            previous, last_good, flow = None, None, 0.
            continue
        bp, ap = max(book.b), min(book.a)
        bq, aq = float(book.b[bp]), float(book.a[ap])
        if not (0 < bp < ap and bq > 0 and aq > 0 and math.isfinite(bq + aq)):
            totals['invalid_quotes'] += 1
            previous, last_good, flow = None, None, 0.
            continue
        current = bp, bq, ap, aq
        if previous is None or clock - last_good > MAX_SILENCE:
            if previous is not None:
                totals['silence_breaks'] += 1
            run += 1
            flow = 0.
        else:
            flow += ofi(previous, current)
        stamp.append(clock)
        mid.append(float((bp + ap) / 2))
        depth.append((bq + aq) / 2.)
        cumulative.append(flow)
        segment.append(run)
        previous, last_good = current, clock
    totals['accepted_quotes'] = len(stamp)
    totals['segments'] = run
    return tuple(np.asarray(v) for v in (stamp, mid, depth, cumulative, segment)), totals


def grid_frames(book, start, end, audit=None):
    t, mid, depth, cumulative, seg = book
    if not len(t):
        raise ValueError('No accepted L2 quotes. Check the snapshot and sequence counts.')
    audit = Counter() if audit is None else audit
    for decision in range(start, end, GRID):
        i = np.searchsorted(t, decision, side='right') - 1
        j = np.searchsorted(t, decision - LOOKBACK, side='right') - 1
        if j < 0 or i < 0:
            audit['no_history'] += 1
            continue
        if t[i] < decision - MAX_QUOTE_AGE or t[j] < decision - LOOKBACK - MAX_QUOTE_AGE:
            audit['stale_feature_quotes'] += 1
            continue
        if seg[i] != seg[j]:
            audit['feature_gap'] += 1
            continue
        yield (decision, int(i), int(j),
               (mid[i] / mid[j] - 1.) * 1e4, (cumulative[i] - cumulative[j]) / depth[i])


def build_rows(book, start, split, end):
    t, mid, _, _, seg = book
    if not len(t):
        raise ValueError('No accepted L2 quotes. Check the snapshot and sequence counts.')
    audit = Counter(grid_slots=len(range(start, end, GRID)))
    rows = []
    # Keep feature computation isolated from label indexing.
    for d, i, j, ret, imbalance in grid_frames(book, start, end, audit):
        a = np.searchsorted(t, d + LATENCY, side='left')
        if a == len(t):
            audit['no_entry_observed'] += 1
            continue
        if t[a] - d - LATENCY > MAX_DELAY or seg[a] != seg[i]:
            audit['entry_delay_or_gap'] += 1
            continue
        scheduled_exit = int(t[a]) + HORIZON
        boundary = split if d < split else end
        if scheduled_exit >= boundary:
            audit['label_at_split_or_end'] += 1
            continue
        b = np.searchsorted(t, scheduled_exit, side='left')
        if b == len(t):
            audit['no_exit_observed'] += 1
            continue
        if t[b] >= boundary:
            audit['label_at_split_or_end'] += 1
            continue
        if seg[b] != seg[a] or t[b] - scheduled_exit > MAX_DELAY:
            audit['exit_delay_or_gap'] += 1
            continue
        rows.append((d, int(t[i]), int(t[j]), int(t[a]), int(t[b]), int(seg[i]),
                     ret, imbalance, (mid[b] / mid[a] - 1.) * 1e4,
                     'train' if d < split else 'test'))
    audit['eligible'] = len(rows)
    audit['other_ineligible'] = audit['grid_slots'] - sum(v for k, v in audit.items()
                                                         if k != 'grid_slots')
    return pd.DataFrame(rows, columns=['signal_ns','feature_ns','baseline_ns','entry_ns',
                                        'exit_ns','segment','past_mid_bps','ofi_norm',
                                        'future_mid_bps','split']), audit


def score(rows):
    train = rows.loc[rows.split.eq('train')]
    test = rows.loc[rows.split.eq('test')].copy()
    if min(len(train), len(test)) < 30:
        raise ValueError(f'Insufficient eligible grid rows: train={len(train)} test={len(test)}')
    fit = {}
    for label, names in [('price', ['past_mid_bps']), ('price_ofi', ['past_mid_bps','ofi_norm'])]:
        x = train[names].to_numpy()
        center = x.mean(axis=0)
        scale = x.std(axis=0)
        scale[scale < 1e-12] = 1.
        a = (x - center) / scale
        beta, _, rank, _ = np.linalg.lstsq(np.column_stack((np.ones(len(a)), a)),
                                          train.future_mid_bps, rcond=None)
        z = (test[names].to_numpy() - center) / scale
        test[label + '_pred_bps'] = beta[0] + z @ beta[1:]
        fit[label] = dict(columns=names, center=center.tolist(), scale=scale.tolist(),
                          coefficients=beta.tolist(), rank=int(rank))
    results = []
    hours = pd.to_datetime(test.signal_ns, utc=True, unit='ns').dt.floor('h')

    def aggregate(group, block):
        y = group.future_mid_bps.to_numpy()
        p, q = (group[f'{n}_pred_bps'].to_numpy() for n in ('price','price_ofi'))
        ep, eq = np.abs(y-p), np.abs(y-q)
        moving = y != 0
        hit = lambda x: float((np.sign(y[moving]) == np.sign(x[moving])).mean()) if moving.any() else None
        results.append(dict(block=block, n=len(group), n_moving=int(moving.sum()),
                            mae_price_bps=ep.mean(), mae_price_ofi_bps=eq.mean(),
                            mae_improvement_bps=(ep-eq).mean(),
                            rmse_price_bps=np.sqrt(np.mean((y-p)**2)),
                            rmse_price_ofi_bps=np.sqrt(np.mean((y-q)**2)),
                            direction_price=hit(p), direction_price_ofi=hit(q)))
    aggregate(test, 'ALL_TEST')
    for hour, group in test.groupby(hours):
        aggregate(group, hour.isoformat())
    # Three fixed offsets, 15 seconds apart within each sub-grid.
    for offset in (0, 5, 10):
        group = test.loc[((test.signal_ns // S) % 15).eq(offset)]
        if len(group):
            aggregate(group, f'NONOVERLAP_GRID_{offset}s')
    return test, pd.DataFrame(results), fit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--day', default='2026-12-18', help='UTC yyyy-mm-dd')
    p.add_argument('--start-hour', type=int, default=4)
    p.add_argument('--split-hour', type=int, default=9)
    p.add_argument('--end-hour', type=int, default=15, help='exclusive, UTC')
    p.add_argument('--root', type=Path, default=Path('reports/orderbook_lab/BTCUSDT'))
    p.add_argument('--out', type=Path, required=True, help='must not exist')
    a = p.parse_args()
    if not 0 <= a.start_hour < a.split_hour < a.end_hour <= 24:
        p.error('Require 0 <= start < split < end <= 24')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', a.day):
        p.error('Expected yyyy-mm-dd')
    if a.out.exists():
        p.error('Output directory already exists')
    day = datetime.strptime(a.day, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if day + timedelta(hours=a.end_hour) > now:
        p.error('Only previously closed UTC hour files may be read')
    start, split, end = (receipt_ns(day + timedelta(hours=h))
                         for h in (a.start_hour, a.split_hour, a.end_hour))
    paths = [a.root / f"raw-{day:%Y%m%d}-{h:02d}.jsonl.gz" for h in range(a.start_hour, a.end_hour)]
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        p.error('Missing expected files: ' + ', '.join(missing))
    from .local_book import Book, Gap
    files = []
    book, replay_counts = replay(raw_rows(paths, files), Book, Gap)
    print('REPLAY:', dict(replay_counts), flush=True)
    rows, eligibility = build_rows(book, start, split, end)
    print('GRID:', dict(eligibility), flush=True)
    test, summary, fit = score(rows)
    manifest = dict(symbol='BTCUSDT', source_root=str(a.root), files=files,
                    start_ns=start, split_ns=split, end_exclusive_ns=end,
                    first_quote_ns=int(book[0][0]), last_quote_ns=int(book[0][-1]),
                    lookback_ns=LOOKBACK, grid_ns=GRID, latency_ns=LATENCY,
                    horizon_from_entry_ns=HORIZON, max_quote_age_ns=MAX_QUOTE_AGE,
                    max_target_delay_ns=MAX_DELAY, max_silence_ns=MAX_SILENCE,
                    replay=dict(replay_counts), grid=dict(eligibility),
                    train_rows=int(rows.split.eq('train').sum()), test_rows=len(test), fit=fit,
                    target='future mid return in bps; not an executable return',
                    acceptance='intraday diagnostic only; compare MAE and hourly consistency')
    a.out.mkdir(parents=True, exist_ok=False)
    (a.out/'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    rows.to_csv(a.out/'eligible_rows.csv', index=False)
    test.to_csv(a.out/'test_predictions.csv', index=False)
    summary.to_csv(a.out/'summary.csv', index=False)
    print(summary.round(5).to_string(index=False))
    print(f'OFI_BOOK_ONLY_PILOT_DONE {a.out}', flush=True)


if __name__ == '__main__':
    main()

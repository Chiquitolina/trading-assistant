from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from .ofi_book_only import S, build_rows, grid_frames, ofi, raw_rows, replay, score


class Gap(Exception):
    pass


class FixtureBook:
    """Synthetic Book with the same public interface as the collector."""
    def __init__(self, data):
        self.id = data['id']
        self.b = {100: 2.}
        self.a = {102: 3.}
        self.ready = False

    def apply(self, update):
        if update['id'] <= self.id:
            return False
        if update['id'] != self.id + 1:
            raise Gap
        for side, levels in [('b', self.b), ('a', self.a)]:
            for p, q in update[side]:
                if q:
                    levels[p] = q
                else:
                    levels.pop(p, None)
        self.id = update['id']
        self.ready = True
        return True


def row(t, n, b=(), a=(), kind='depth', session='session'):
    return dict(recv_ns=t, kind=kind, session=session, data=dict(id=n, b=b, a=a))


def observed(n=200):
    t = np.arange(n, dtype=np.int64) * (S // 2)
    return (t, 100. + np.arange(n) / 200, np.full(n, 4.),
            np.arange(n, dtype=float), np.ones(n, dtype=np.int64))


class PilotTests(unittest.TestCase):
    def test_ofi_same_price(self):
        self.assertEqual(ofi((100, 2, 102, 3), (100, 4, 102, 1)), 4)

    def test_improved_or_weaker_best_prices(self):
        self.assertEqual(ofi((100, 2, 104, 3), (101, 6, 103, 8)), -2)
        self.assertEqual(ofi((101, 6, 103, 8), (100, 2, 104, 3)), 2)

    def test_gap_stale_snapshot_zero_deletes_and_late_buffer(self):
        r = [row(S, 100, kind='snapshot'), row(0, 101, b=[(100, 4)]),
             row(2*S, 101), row(3*S, 102, b=[(100, 0), (99, 3)]),
             row(4*S, 104), row(5*S, 105), row(6*S, 200, kind='snapshot',session='b'),
             row(7*S, 201,session='b')]
        (t, m, _, c, sid), audit = replay(r, FixtureBook, Gap)
        self.assertEqual(t.tolist(), [S, 3*S, 7*S])
        self.assertEqual(c.tolist(), [0., -4., 0.])
        self.assertEqual(sid.tolist(), [1, 1, 2])
        self.assertEqual(m.tolist(), [101., 100.5, 101.])
        self.assertEqual(audit['sequence_breaks'], 1)
        self.assertEqual(audit['receipt_regressions'], 1)
        self.assertEqual(audit['unbridged_updates'], 1)

    def test_silence_break(self):
        r = [row(0, 0, kind='snapshot'), row(S, 1), row(4*S, 2, b=[(100, 6)])]
        (t, _, _, c, sid), audit = replay(r, FixtureBook, Gap)
        self.assertEqual(sid.tolist(), [1, 2])
        self.assertEqual(c.tolist(), [0., 0.])
        self.assertEqual(audit['silence_breaks'], 1)

    def test_features_equal_on_truncated_prefix(self):
        q = observed()
        prefix = [x[q[0] <= 20*S] for x in q]
        self.assertEqual(list(grid_frames(q, 0, 21*S)),
                         list(grid_frames(prefix, 0, 21*S)))

    def test_latency_horizon_purge_and_gaps(self):
        q = observed()
        q[-1][70:90] = 2
        q[-1][90:] = 3
        a, audit = build_rows(q, 0, 30*S, 100*S)
        self.assertTrue((a.entry_ns >= a.signal_ns + S//2).all())
        self.assertTrue((a.exit_ns >= a.entry_ns + 10*S).all())
        self.assertTrue((a[a.split.eq('train')].exit_ns < 30*S).all())
        self.assertTrue((a.feature_ns <= a.signal_ns).all())
        self.assertNotIn(30*S, a.signal_ns.tolist())
        self.assertEqual(audit['other_ineligible'], 0)
        self.assertEqual(audit['grid_slots'], sum(v for k,v in audit.items() if k != 'grid_slots'))

    def test_train_only_fit_and_shared_rows(self):
        n = 80
        frame = pd.DataFrame(dict(signal_ns=np.arange(n) * 5 * S,
                       split=['train']*40+['test']*40, past_mid_bps=np.arange(n) % 5,
                       ofi_norm=np.arange(n) % 3))
        frame['future_mid_bps'] = 3. + frame.past_mid_bps + 2.*frame.ofi_norm
        predictions, summary, fit = score(frame)
        self.assertEqual(len(predictions), 40)
        self.assertGreater(summary.iloc[0].mae_improvement_bps, .5)
        frame.loc[frame.split.eq('test'), 'future_mid_bps'] *= 1000
        self.assertEqual(fit, score(frame)[2])
        np.testing.assert_array_equal(predictions.price_ofi_pred_bps, score(frame)[0].price_ofi_pred_bps)

    def test_gzip_manifest_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'raw.jsonl.gz'
            content = gzip.compress((json.dumps(row(S, 1)) + '\n').encode())
            p.write_bytes(content)
            manifest = []
            self.assertEqual(len(list(raw_rows([p], manifest))), 1)
            self.assertEqual(manifest[0]['sha256'], hashlib.sha256(content).hexdigest())
            p.write_bytes(content[:-4])
            with self.assertRaises(EOFError):
                list(raw_rows([p], []))


if __name__ == '__main__':
    unittest.main()

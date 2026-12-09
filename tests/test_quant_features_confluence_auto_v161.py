import unittest

import pandas as pd

from dashboard.views.quant_features_confluence_auto_v161 import (
    DOWN, MISSING, SMALL, UP, VARIABLE, compare_matrix,
)


def example(pattern, counts):
    rows = []
    for period, (yes, no) in zip(('dev', 'check'), counts):
        for bucket, good in [('YES', yes), ('NO', no), ('UNKNOWN', 6)]:
            rows.append(dict(run='parent', tf=15, direction='SHORT', profile='ALL',
                             horizon_min=60, pattern=pattern, split=period, bucket=bucket,
                             evaluable=100, assets=15, good_low_adverse=good, adverse=10))
    return pd.DataFrame(rows)


class AutomaticMatrix(unittest.TestCase):
    def test_periods_compare_rates_and_rank_by_weaker_period(self):
        matrix = pd.concat([
            example('up', [(33, 20), (29, 20)]), example('down', [(10, 20), (17, 20)]),
            example('variable', [(25, 20), (10, 20)]), example('baseline', [(32, 20)] * 2)
            .assign(pattern='BASELINE', bucket='ALL')])
        result = compare_matrix(matrix).set_index('pattern')
        self.assertEqual(list(result.index), ['up', 'down', 'variable'])
        self.assertEqual(list(result.lectura), [UP, DOWN, VARIABLE])
        self.assertEqual(result.loc['up', 'magnitud_comun_pp'], 9)
        self.assertAlmostEqual(result.loc['up', 'desconocido_pct_check'], 100 / 3)

    def test_small_missing_and_zero(self):
        small = example('small', [(30, 20)] * 2)
        small.loc[0, 'assets'] = 9
        missing = example('missing', [(30, 20)] * 2).iloc[:3]
        zero = example('zero', [(30, 20)] * 2)
        zero.loc[1, ['evaluable', 'good_low_adverse', 'adverse']] = 0
        result = compare_matrix(pd.concat([small, missing, zero])).set_index('pattern')
        self.assertEqual(result.loc['small', 'lectura'], SMALL)
        self.assertEqual(result.loc['missing', 'lectura'], MISSING)
        self.assertTrue(pd.isna(result.loc['zero', 'buenos_pct_dev_NO']))

    def test_contexts_and_duplicates(self):
        f = example('a', [(30, 20)] * 2)
        result = compare_matrix(pd.concat([f, f.assign(profile='second'), f.assign(run='hourly')]))
        self.assertEqual(len(result), 3)
        with self.assertRaises(ValueError):
            compare_matrix(pd.concat([f, f]))

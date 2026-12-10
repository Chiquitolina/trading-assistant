import unittest

import pandas as pd

from dashboard.views.quant_features_cases_v162 import cases_for_row, selected_position


class DrilldownTests(unittest.TestCase):
    def setUp(self):
        self.rank = {'tf': 3, 'direction': 'LONG', 'horizon_min': 5,
                     'profile': 'ALL', 'pattern': 'p_cvd_div',
                     'n_dev_YES': 1, 'buenos_dev_YES': 1, 'n_check_YES': 1,
                     'buenos_check_YES': 0, 'n_check_UNKNOWN': 1, 'n_check_NO': 1,
                     'buenos_check_NO': 1}
        self.parent = dict(calibration_end_ms=0, development_end_ms=100, end_ms=300)
        self.manifest = dict(start_ms=10, end_ms=200)
        self.cases = pd.DataFrame(dict(close_ms=[10, 15, 100, 101, 111, 121, 150, 201],
                                       end=[11, 30, 105, 130, 135, 130, 165, 202],
                                       outcome0=['GOOD_LOW_ADVERSE']*3 + ['MIXED'] +
                                                ['GOOD_LOW_ADVERSE']*4,
                                       p_cvd_div=[1,1,1,1,0,None,1,1], tf=3, direction='LONG',
                                       cohort_ALL=[True]*6+[False,True], symbol='XYZ',
                                       pair_id=list('abcdefgh')))

    def inspect(self, periods, bucket):
        def classify(frame, h, lo, hi):
            return frame.outcome0.where(frame.end.le(hi), 'CENSORED')
        return cases_for_row(self.cases, self.rank, self.manifest, self.parent, periods, bucket, classify)

    def test_dates_and_split_censoring_in_combined_period(self):
        out = self.inspect(('dev','check'), 'YES')
        self.assertEqual(list(out.pair_id), ['b', 'c', 'd'])
        self.assertEqual(list(out.outcome), ['GOOD_LOW_ADVERSE', 'CENSORED', 'MIXED'])
        self.assertEqual(list(out.periodo), ['dev', 'dev', 'check'])

    def test_unknown_and_absent_are_separate(self):
        self.assertEqual(list(self.inspect(('check',), 'UNKNOWN').pair_id), ['f'])
        self.assertEqual(list(self.inspect(('check',), 'NO').pair_id), ['e'])

    def test_failed_reconciliation(self):
        self.rank['n_check_YES'] = 999
        with self.assertRaisesRegex(ValueError, '999'):
            self.inspect(('check',), 'YES')

    def test_selection_uses_original_position(self):
        class UI:
            def dataframe(self, data, *, on_select, **kwargs):
                return {'selection': {'rows': [1]}}
        table = self.cases.iloc[[4, 1]]
        pos = selected_position(UI(), table, 'cases', 'Caso', str)
        self.assertEqual(table.iloc[pos].pair_id, 'b')

    def test_older_picker_and_initial_no_selection(self):
        class UI:
            def dataframe(self, data, use_container_width):
                pass
            def selectbox(self, name, options, key, format_func):
                return options[0]
        self.assertIsNone(selected_position(UI(), self.cases, 'cases', 'Caso', str))

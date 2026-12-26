from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import csi_group_cv as cv


class GroupCVTests(unittest.TestCase):
    def setUp(self):
        self.groups = {k: [(0.01 * i, i >= 8) for i in range(16)] for k in cv.GROUPS}

    def test_order_and_budget(self):
        subset = {k: self.groups[k] for k in (1, 2, 3, 4)}
        with patch.object(cv, 'select', wraps=cv.select) as select:
            first = cv.fit_training(subset, (1, 2, 3, 4), 13)
            self.assertEqual(select.call_count, 6)
            for call in select.call_args_list:
                self.assertEqual(call.args[2], 12)
                self.assertTrue(all(type(s) is float for s in call.args[0]))
        self.assertEqual(first, cv.fit_training(subset, (1, 2, 3, 4), 13))
        with self.assertRaises(ValueError):
            cv.fit_training(self.groups, (1, 2, 3, 4), 0)
        with self.assertRaises(ValueError):
            cv.fit_training(subset, (1, 2, 3, 3), 0)
        with self.assertRaises(ValueError):
            cv.fit_training(subset, (1, 2, 3, 4), 0, budget=17)

    def test_no_test_input_during_fitting_and_missing_kept(self):
        self.groups[3].append((None, True))
        with patch.object(cv, 'fit_training', wraps=cv.fit_training) as train:
            fold = cv.evaluate_fold(self.groups, 3, seeds=1)
            self.assertEqual(train.call_count, 24)
            self.assertTrue(all(3 not in call.args[0] for call in train.call_args_list))
            self.assertEqual(len({call.args[1] for call in train.call_args_list}), 24)
        self.assertEqual(fold['windows'], 17)
        for value in fold['metrics'].values():
            self.assertEqual(value['missing'], 1)
            self.assertLess(value['balanced_accuracy'], 1)

    def test_reject_unpinned_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'empty_01.csv').write_bytes(b'not the original')
            with self.assertRaisesRegex(ValueError, 'unverified'):
                cv.load_sessions(Path(d))

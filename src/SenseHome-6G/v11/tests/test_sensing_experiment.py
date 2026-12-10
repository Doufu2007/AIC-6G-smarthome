import unittest

from sensing import Transition
from sensing_experiment import capture_schedule, compare_drift_rounds, compare_queries


class SensingExperimentTests(unittest.TestCase):
    def test_schedule_is_reproducible_and_blocks_all_counterbalanced_conditions(self):
        rows = capture_schedule(seed=42, area='study')
        self.assertEqual(rows, capture_schedule(seed=42, area='study'))
        self.assertNotEqual(rows, capture_schedule(seed=43, area='study'))
        self.assertEqual(len(rows), 96)
        self.assertEqual(len({row['trial_id'] for row in rows}), 96)
        for batch in {row['batch'] for row in rows}:
            block = [row for row in rows if row['batch'] == batch]
            self.assertEqual(len({(row['condition'], row['visibility']) for row in block}), 12)
            self.assertEqual(len({row['split'] for row in block}), 1)
        self.assertTrue(all('ground_truth_state' not in row for row in rows))
        self.assertTrue(all(row['action'] in ('open', 'close') for row in rows if row['stop_early']))

    def test_query_comparison_never_substitutes_truth_and_uses_common_budget(self):
        rows = [
            {'trial_id': 'a', 'truth': 'open', 'baseline_state': 'open',
             'confidence': 0.9, 'query_state': 'closed', 'query_ms': 50},
            {'trial_id': 'b', 'truth': 'closed', 'baseline_state': 'unknown',
             'confidence': 0.4, 'query_state': 'closed', 'query_ms': 50},
            {'trial_id': 'c', 'truth': 'closed', 'baseline_state': 'unknown',
             'confidence': 0.3, 'query_state': 'closed', 'query_ms': 500},
        ]
        result = compare_queries(rows, budget=2, deadline_ms=100, threshold=0.6, seed=42)
        self.assertEqual(result['baseline']['correct'], 1)
        self.assertEqual(result['adaptive']['correct'], 2)
        self.assertEqual(result['adaptive']['used_queries'], 2)
        self.assertEqual(result['adaptive']['timeout_queries'], 1)
        self.assertEqual(result['adaptive']['abstain'], 1)
        self.assertLessEqual(result['fixed']['used_queries'], result['budget'])

    def test_trial_prefix_allows_disjoint_rounds_and_rejects_path_characters(self):
        first = capture_schedule(seed=42, area='study', prefix='shift-01')
        second = capture_schedule(seed=43, area='study', prefix='shift-02')
        self.assertTrue(all(trial['batch'].startswith('shift-01-round-') for trial in first))
        self.assertTrue(all(trial['trial_id'].startswith(trial['batch']) for trial in first))
        self.assertFalse({trial['trial_id'] for trial in first} & {trial['trial_id'] for trial in second})
        with self.assertRaisesRegex(ValueError, 'prefix'):
            capture_schedule(seed=42, area='study', prefix='../shift-01')

    def test_drift_rounds_share_budget_holdout_and_reject_reused_captures(self):
        def sample(trial_id, batch, csi, result):
            return Transition(trial_id, 'closed', 'open', csi, result), {
                'batch': batch, 'raw_csi_sha256': trial_id, 'area_id': 'study', 'visibility': 'occluded',
            }

        seed = [sample('train1', 'train', 'motion', 'open'),
                sample('train2', 'train', 'quiet', 'closed')]
        rounds = [{
            'name': f'drift-{number}',
            'pool': [sample(f'p{number}1', f'pool-{number}', 'motion', 'open'),
                     sample(f'p{number}2', f'pool-{number}', 'quiet', 'partial')],
            'holdout': [sample(f'h{number}', f'held-{number}', 'quiet', 'partial')],
        } for number in range(3)]
        final = [sample('final', 'final-holdout', 'quiet', 'partial')]
        result = compare_drift_rounds(seed, rounds, final, area='study', budget=1, seed=42)
        self.assertEqual(len(result['rounds']), 3)
        for block in result['rounds']:
            self.assertEqual(len(block['selected']['fixed']), len(block['selected']['adaptive']))
            self.assertEqual(block['scores']['frozen']['total'], block['scores']['adaptive']['total'])
        self.assertEqual(result['final']['adaptive']['total'], 1)
        with self.assertRaisesRegex(ValueError, 'batch'):
            compare_drift_rounds(seed, rounds, rounds[-1]['pool'], area='study', budget=1, seed=42)

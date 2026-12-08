from pathlib import Path
import tempfile
import unittest

from rsi import ModelRegistry
from sensing import Transition


def trial(sample_id, observed, truth, *, batch=None):
    return Transition(sample_id, 'closed', 'open', observed, truth), {
        'raw_csi_sha256': sample_id, 'batch': batch or sample_id, 'area_id': 'study',
    }


class ModelRegistryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'models.sqlite'
        self.registry = ModelRegistry(self.path)
        self.training = [trial('train1', 'motion', 'open'), trial('train2', 'motion', 'open'),
                         trial('train3', 'quiet', 'closed')]
        self.fixed = [trial('fixed', 'motion', 'open')]
        self.holdout = [trial('hold1', 'motion', 'open'), trial('hold2', 'quiet', 'closed')]
        self.shadow = [trial('shadow1', 'motion', 'open'), trial('shadow2', 'quiet', 'closed')]
        self.registry.initialize('study', 'baseline', self.training, operator='reviewer')

    def evaluate(self, version, training=None):
        return self.registry.evaluate('study', version, training or self.training, self.fixed,
                                      self.holdout, self.shadow, max_model_ms=100)

    def test_promote_uses_evaluation_and_restart_preserves_prediction_then_rollback(self):
        with self.assertRaisesRegex(ValueError, 'eligible'):
            self.registry.promote('study', 'candidate', operator='reviewer')
        self.assertTrue(self.evaluate('candidate')['eligible'])
        self.registry.promote('study', 'candidate', operator='reviewer')
        restarted = ModelRegistry(self.path)
        self.assertEqual(restarted.predict('study', 'closed', 'open', 'quiet')['predicted_state'], 'closed')
        self.assertIsNone(restarted.predict('bedroom', 'closed', 'open', 'quiet'))
        restarted.rollback('study', operator='reviewer', reason='trial done')
        self.assertEqual(ModelRegistry(self.path).predict('study', 'closed', 'open', 'quiet')['predicted_state'], 'open')
        history = restarted.report()['areas']['study']['history']
        self.assertEqual([item['operation'] for item in history], ['initialize', 'evaluate', 'promote', 'rollback'])

    def test_cannot_promote_against_a_changed_generation_even_after_rollback(self):
        self.evaluate('candidate1')
        self.evaluate('candidate2')
        self.registry.promote('study', 'candidate1', operator='reviewer')
        self.registry.rollback('study', operator='reviewer', reason='rollback')
        with self.assertRaisesRegex(ValueError, 'eligible'):
            self.registry.promote('study', 'candidate2', operator='reviewer')

    def test_runtime_rollback_requires_distinct_consecutive_verified_conflicts(self):
        self.assertTrue(self.evaluate('candidate')['eligible'])
        self.registry.promote('study', 'candidate', operator='reviewer')
        self.assertFalse(self.registry.record_runtime_check('study', 'candidate', '01', 'conflict'))
        self.assertFalse(self.registry.record_runtime_check('study', 'candidate', '01', 'conflict'))
        self.assertFalse(self.registry.record_runtime_check('study', 'candidate', '02', 'corroborated'))
        self.assertFalse(self.registry.record_runtime_check('study', 'candidate', '03', 'conflict'))
        restarted = ModelRegistry(self.path)
        self.assertFalse(restarted.record_runtime_check('study', 'candidate', '04', 'conflict'))
        self.assertTrue(restarted.record_runtime_check('study', 'candidate', '05', 'conflict'))
        summary = restarted.report()['areas']['study']
        self.assertEqual(summary['active_version'], 'baseline')
        self.assertEqual(summary['history'][-1]['operation'], 'rollback')
        self.assertFalse(restarted.record_runtime_check('study', 'candidate', '06', 'conflict'))

    def test_rejects_same_batch_across_splits_and_safety_regression(self):
        fixed = [trial('different-sample', 'motion', 'open', batch='train1')]
        with self.assertRaisesRegex(ValueError, 'batch'):
            self.registry.evaluate('study', 'leak', self.training, fixed,
                                   self.holdout, self.shadow, max_model_ms=100)
        wrong_training = [trial('wrong1', 'motion', 'closed'), trial('wrong2', 'quiet', 'closed')]
        self.assertFalse(self.evaluate('wrong', wrong_training)['eligible'])
        with self.assertRaisesRegex(ValueError, 'eligible'):
            self.registry.promote('study', 'wrong', operator='reviewer')

from datetime import datetime, timedelta, timezone
import json
import random
import tempfile
import unittest
from pathlib import Path

from csi_calibration import calibrate, fit_threshold, read_profile, score_motion
from csi_public import select
from sensing import Transition, amplitude_scores, observe_csi
from sensing_experiment import compare_drift_rounds
from stream_csi import collect_window
from test_sensing import sample
import test_csi_acceptance as fixtures


class CalibrationTests(unittest.TestCase):
    def test_gain_and_outlier_robustness(self):
        raw, score = amplitude_scores([[2, 3], [20, 30], [5, 0], [4, 6], [8, 12]])
        self.assertGreater(raw, 5)
        self.assertAlmostEqual(score, 0)
        self.assertIsNone(amplitude_scores([[0, 0], [1, 2]])[1])
        frames = [sample(i, [0, 0, 0, 0]) for i in range(4)]
        self.assertEqual(observe_csi(frames, shape_threshold=0.1)['status'], 'missing')

    def test_balanced_threshold_and_explicit_abstentions(self):
        threshold = fit_threshold([(0, False)] * 9 + [(0.8, True), (0.7, False)])
        self.assertEqual(threshold, 0.75)
        stats = score_motion([(None, True), (1, True), (0, False)], threshold)
        self.assertEqual((stats['correct'], stats['missing'], stats['balanced_accuracy']), (2, 1, .75))
        with self.assertRaises(ValueError):
            fit_threshold([(0, False), (0, True)])

    def test_schedule_requires_independent_references_and_never_fits_on_blind(self):
        fixture = fixtures.CaptureAcceptanceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for index, trial in enumerate(fixture.trials):
            path = fixture.capture(trial, source='esp_csi_serial')
            info = json.loads(path.read_text(encoding='utf8'))
            if index == 0:
                with self.assertRaisesRegex(ValueError, 'independent'):
                    calibrate(fixture.schedule, fixture.directory, 2)
            stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=index)
            info['ground_truth_source'] = 'home_assistant_position_sensor'
            info['position_sensor'] = 'sensor.test_position'
            start, end = info['events']
            start['captured_at_utc'] = stamp.isoformat()
            end.update(position_pct={'open': 100, 'closed': 0, 'partial': 50}[end['state']],
                       captured_at_utc=(stamp + timedelta(seconds=2.5)).isoformat())
            path.write_text(json.dumps(info), encoding='utf8')
        result = calibrate(fixture.schedule, fixture.directory, 2)
        profile = fixture.directory / 'profile.json'
        profile.write_text(json.dumps(result['profile']), encoding='utf8')
        self.assertEqual(read_profile(profile, '书房', 2)['channel'], 6)
        with self.assertRaises(ValueError):
            read_profile(profile, 'other', 2)
        # Change an evaluation label and its independent evidence consistently.
        flipped = 'open' if end['state'] == 'closed' else 'closed'
        end.update(state=flipped, position_pct=100 if flipped == 'open' else 0)
        info['trial']['ground_truth_state'] = flipped
        path.write_text(json.dumps(info), encoding='utf8')
        self.assertEqual(calibrate(fixture.schedule, fixture.directory, 2)['profile'], result['profile'])

    def test_live_shape_is_shadow_and_wrong_channel_is_rejected(self):
        packet = ('\n'.join(sample(i, [0, 3, 0, 4]) for i in range(4)) + '\n').encode()
        for channel in (11, 6):
            clock = iter([0, 0.1, 2])
            result = collect_window(lambda _: packet, area='study', window_seconds=2,
                                    clock=lambda: next(clock),
                                    profile={'area_id': 'study', 'window_seconds': 2, 'channel': channel,
                                             'training_digest': '1' * 64, 'threshold': .1})
            self.assertEqual(result['shape_status'], 'quiet' if channel == 11 else 'missing')

    def test_query_budget_without_access_to_any_labels(self):
        features = [i / 100 for i in range(100)] + [None]
        for adaptive in (False, True):
            selection = select(features, .5, 12, random.Random(42), adaptive)
            self.assertEqual(len(set(selection)), 12)
            self.assertNotIn(100, selection)

    def test_rsi_spreads_queries_and_refuses_unverified_real_labels(self):
        def row(i, batch, csi='motion'):
            return (Transition(str(i), 'closed', 'open', csi, 'open'),
                    {'area_id': 'home', 'batch': batch, 'raw_csi_sha256': str(i)})
        train = [row('a', 'train')]
        rounds = [{'name': str(i), 'pool': [row(i*10 + j, f'p{i}', 'quiet' if j < 4 else 'motion')
                                             for j in range(5)],
                   'holdout': [row(i*10+5, f'h{i}')]} for i in range(3)]
        final = [row('z', 'final')]
        stats = compare_drift_rounds(train, rounds, final, area='home', budget=2, seed=42)
        self.assertIn('4', stats['rounds'][0]['selected']['adaptive'])
        self.assertEqual(len(stats['paired_final_adaptive_vs_fixed']['batch_deltas']), 1)
        final[0][1]['source'] = 'esp_csi_serial'
        with self.assertRaisesRegex(ValueError, 'independent'):
            compare_drift_rounds(train, rounds, final, area='home', budget=2, seed=42)

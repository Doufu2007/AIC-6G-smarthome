import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import evaluate_csi


class EvaluateCsiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def capture(self, batch, trial_id, *, amplitudes=(4, 40, 4, 40), next_state='open',
                corrupt_sequence=False, status='complete', label_status='complete',
                marker_state=None, truth_elapsed=3.5, malformed_row=False):
        folder = self.directory / batch
        folder.mkdir(exist_ok=True)
        raw = folder / f'{trial_id}.csv'
        timings = folder / f'{trial_id}.timestamps.csv'
        manifest = folder / f'{trial_id}.metadata.json'
        # Changing frames outside the measured window must not affect its CSI status.
        frames = [(0.2, 115), (0.5, 4)]
        frames.extend(zip((1, 1.25, 1.5, 1.75), amplitudes))
        frames.append((3.25, 115))
        utc = '2026-11-26T10:00:00+00:00'
        raw_rows = [
            f'CSI_DATA,{index},fixture-{trial_id},-30,11,-96,32,4,6,0,47,0,4,0,"[0,{amp},0,4]"'
            for index, (_, amp) in enumerate(frames, 1)
        ]
        if malformed_row:
            frames.insert(-1, (2.0, None))
            raw_rows.insert(-1, 'CSI_DATA,20')
        raw.write_text('\n'.join(raw_rows) + '\n', encoding='utf-8')
        with timings.open('w', encoding='utf-8', newline='') as output:
            rows = csv.writer(output)
            rows.writerow(('frame_index', 'sequence', 'captured_at_utc', 'elapsed_seconds', 'phase'))
            for index, ((elapsed, _), raw_row) in enumerate(zip(frames, raw_rows), 1):
                sequence = next(csv.reader([raw_row]))[1]
                if corrupt_sequence and index == 2:
                    sequence = '100'
                rows.writerow((index, sequence, utc, elapsed, 'baseline' if elapsed < 1 else 'action'))
        manifest.write_text(json.dumps({
            'capture_status': status,
            'label_status': label_status,
            'source': 'esp_csi_serial',
            'trial': {'trial_id': trial_id, 'initial_state': 'closed', 'action': 'open',
                      'ground_truth_state': next_state, 'visibility': 'occluded'},
            'events': [
                {'kind': 'action_prompted', 'elapsed_seconds': 0.8},
                {'kind': 'action_started', 'elapsed_seconds': 1.0},
                {'kind': 'ground_truth_observed', 'elapsed_seconds': truth_elapsed,
                 'state': marker_state if marker_state is not None else next_state},
            ],
            'duration_seconds': 4.0,
            'frame_count': len(frames),
            'raw_csv': raw.name,
            'timestamps_csv': timings.name,
        }), encoding='utf-8')
        return manifest

    def test_cli_compares_models_on_same_holdout_and_rolls_back(self):
        train = [self.capture('round-a', f'train-{index}') for index in range(2)]
        train.append(self.capture('round-a', 'train-quiet', amplitudes=(4,) * 4, next_state='partial'))
        holdout = [self.capture('round-b', 'holdout-motion'),
                   self.capture('round-b', 'holdout-quiet', amplitudes=(4,) * 4, next_state='partial'),
                   self.capture('round-b', 'holdout-missing', amplitudes=(4,))]
        completed = subprocess.run([
            sys.executable, '-X', 'utf8', '-B', str(Path(evaluate_csi.__file__).resolve()),
            '--train', *map(str, train), '--holdout', *map(str, holdout),
        ], check=True, capture_output=True, encoding='utf-8')
        report = json.loads(completed.stdout)
        self.assertEqual(report['mode'], 'offline_capture_evaluation')
        self.assertEqual(report['prediction_scope'], 'post_action_state_inference')
        self.assertEqual(report['window_seconds'], 2.0)
        self.assertEqual(report['splits']['holdout']['usable_csi'], 2)
        self.assertEqual(report['splits']['holdout']['samples'][1]['csi_status'], 'quiet')
        self.assertEqual(report['models']['state_action']['correct'], 2)
        self.assertEqual(report['models']['state_action_csi']['correct'], 3)
        self.assertEqual(report['models']['state_action_csi']['abstain'], 0)
        self.assertEqual(report['paired']['all']['candidate_only_correct'], 1)
        self.assertEqual(report['paired']['visibility']['occluded']['count'], 3)
        self.assertEqual(report['paired']['batches'][0]['trial_count'], 3)
        self.assertTrue(report['rsi']['history'][0]['eligible'])
        self.assertEqual([op['operation'] for op in report['rsi']['history']],
                         ['evaluate', 'promote', 'rollback'])
        self.assertEqual(report['rsi']['active_version'], 'state_action')

    def test_rejects_capture_round_leakage_and_duplicate_trial_ids(self):
        train = [self.capture('round-a', 'train')]
        with self.assertRaisesRegex(ValueError, 'batch'):
            evaluate_csi.evaluate_captures(train, [self.capture('round-a', 'holdout')])
        with self.assertRaisesRegex(ValueError, 'Duplicate trial ID'):
            evaluate_csi.evaluate_captures(train, [self.capture('round-b', 'train')])

    def test_rejects_incomplete_or_misaligned_capture_and_mismatched_truth(self):
        train = [self.capture('round-a', 'train')]
        for label, kwargs, message in (
            ('interrupted', {'status': 'interrupted'}, 'incomplete'),
            ('unlabeled', {'label_status': 'incomplete'}, 'incomplete'),
            ('mismatch', {'corrupt_sequence': True}, 'sequence'),
            ('truth', {'marker_state': 'closed'}, 'ground truth'),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, message):
                evaluate_csi.evaluate_captures(train, [self.capture('round-b', label, **kwargs)])

    def test_rejects_copied_capture_in_another_batch_with_a_distinct_trial_id(self):
        train = self.capture('round-a', 'train')
        holdout = self.capture('round-b', 'holdout')
        for suffix in ('.csv', '.timestamps.csv'):
            raw = (train.parent / ('train' + suffix)).read_bytes()
            (holdout.parent / ('holdout' + suffix)).write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'same raw CSI'):
            evaluate_csi.evaluate_captures([train], [holdout])

    def test_position_sensor_evidence_must_match_the_label_and_action_window(self):
        manifest = self.capture('round-b', 'encoder', next_state='partial')
        data = json.loads(manifest.read_text(encoding='utf-8'))
        data.update(ground_truth_source='home_assistant_position_sensor', position_sensor='sensor.encoder')
        data['events'][1]['captured_at_utc'] = '2026-11-26T10:00:01+00:00'
        event = data['events'][2]
        event.update(position_pct=42.5, captured_at_utc='2026-11-26T10:00:03.500000+00:00')
        manifest.write_text(json.dumps(data), encoding='utf-8')
        _, detail = evaluate_csi.load_capture(manifest)
        self.assertEqual(detail['position_reference']['position_pct'], 42.5)
        self.assertEqual(detail['position_reference']['sensor'], 'sensor.encoder')

        for bad in ({'position_pct': 100}, {'captured_at_utc': '2026-11-26T10:00:00+00:00'}):
            with self.subTest(bad=bad):
                data['events'][2] = {**event, **bad}
                manifest.write_text(json.dumps(data), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'position sensor'):
                    evaluate_csi.load_capture(manifest)

    def test_rejects_empty_capture_even_if_marked_complete(self):
        train = self.capture('round-a', 'train')
        holdout = self.capture('round-b', 'empty')
        manifest = json.loads(holdout.read_text(encoding='utf-8'))
        manifest['frame_count'] = 0
        holdout.write_text(json.dumps(manifest), encoding='utf-8')
        (holdout.parent / 'empty.csv').write_text('', encoding='utf-8')
        (holdout.parent / 'empty.timestamps.csv').write_text(
            'frame_index,sequence,captured_at_utc,elapsed_seconds,phase\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'no CSI frames'):
            evaluate_csi.evaluate_captures([train], [holdout])

    def test_requires_truth_after_window_and_accepts_explicit_shorter_window(self):
        train = [self.capture('round-a', 'train')]
        holdout = [self.capture('round-b', 'early-truth', truth_elapsed=2.0)]
        with self.assertRaisesRegex(ValueError, 'ground truth.*window'):
            evaluate_csi.evaluate_captures(train, holdout)
        report = evaluate_csi.evaluate_captures(train, holdout, window_seconds=1.0)
        self.assertEqual(report['splits']['holdout']['samples'][0]['action_window_seconds'], [1.0, 2.0])

    def test_aligned_malformed_frame_counts_toward_discarded_quality(self):
        train = [self.capture('round-a', 'train')]
        holdout = [self.capture('round-b', 'with-malformed-frame', malformed_row=True)]
        report = evaluate_csi.evaluate_captures(train, holdout)
        sample = report['splits']['holdout']['samples'][0]
        self.assertEqual(sample['csi_quality']['valid_frames'], 4)
        self.assertEqual(sample['csi_quality']['discarded_frames'], 1)

    def test_counts_prediction_abstentions_without_unlocking_promotion(self):
        train = [self.capture('round-a', 'train-open'),
                 self.capture('round-a', 'train-partial', next_state='partial')]
        holdout = [self.capture('round-b', 'holdout')]
        report = evaluate_csi.evaluate_captures(train, holdout)
        self.assertEqual(report['models']['state_action']['abstain'], 1)
        self.assertEqual(report['models']['state_action_csi']['abstain'], 1)
        self.assertEqual([op['operation'] for op in report['rsi']['history']], ['evaluate'])

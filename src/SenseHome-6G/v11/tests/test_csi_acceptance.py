import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from sensing_experiment import capture_schedule


class CaptureAcceptanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.schedule = self.directory / 'schedule.json'
        self.trials = capture_schedule(seed=42, area='书房')
        self.schedule.write_text(json.dumps({
            'mode': 'planned_schedule', 'seed': 42, 'trials': self.trials,
        }), encoding='utf-8')

    def capture(self, trial, *, source='fixture', with_schedule=True):
        batch = self.directory / trial['batch']
        batch.mkdir(exist_ok=True)
        prefix = trial['trial_id']
        raw = batch / f'{prefix}.csv'
        times = batch / f'{prefix}.timestamps.csv'
        manifest = batch / f'{prefix}.metadata.json'
        truth = ('partial' if trial['stop_early'] else
                 {'open': 'open', 'close': 'closed', 'hold': trial['initial_state']}[trial['action']])
        frames = (4, 4, 4, 4) if truth == 'partial' or trial['action'] == 'hold' else (4, 40, 4, 40)
        raw.write_text(''.join(
            f'CSI_DATA,{index},fixture-{prefix},-30,11,-96,32,4,6,0,47,0,4,0,"[0,{amplitude},0,4]"\n'
            for index, amplitude in enumerate(frames, 1)
        ), encoding='utf-8')
        with times.open('w', encoding='utf-8', newline='') as handle:
            rows = csv.writer(handle)
            rows.writerow(('frame_index', 'sequence', 'captured_at_utc', 'elapsed_seconds', 'phase'))
            for index in range(1, 5):
                rows.writerow((index, index, '2026-12-10T01:00:00+00:00', 1 + index * 0.25, 'action'))
        description = {
            'capture_status': 'complete', 'label_status': 'complete', 'source': source,
            'ground_truth_source': 'fixture' if source == 'fixture' else 'operator_recorded_position',
            'trial': {'trial_id': prefix, 'room': trial['area_id'], 'board': 'fixture-board',
                      'channel': 6, 'distance_cm': 120, 'placement_notes': 'fixture',
                      'initial_state': trial['initial_state'], 'action': trial['action'],
                      'visibility': trial['visibility'], 'ground_truth_state': truth},
            'events': [{'kind': 'action_started', 'elapsed_seconds': 1},
                       {'kind': 'ground_truth_observed', 'elapsed_seconds': 3.5, 'state': truth}],
            'duration_seconds': 4, 'frame_count': len(frames),
            'raw_csv': raw.name, 'timestamps_csv': times.name,
        }
        if with_schedule:
            description['schedule'] = {'sha256': hashlib.sha256(self.schedule.read_bytes()).hexdigest(),
                                       'condition': trial['condition']}
        manifest.write_text(json.dumps(description), encoding='utf-8')
        return manifest

    def run_report(self, *args):
        script = Path(__file__).resolve().parents[1] / 'sensing_experiment.py'
        return subprocess.run([
            sys.executable, '-X', 'utf8', '-B', str(script), 'capture-report',
            '--schedule', str(self.schedule), '--captures', str(self.directory), *args,
        ], capture_output=True, encoding='utf-8')

    def test_capture_progress_reports_next_trial_after_an_interruption_and_retry(self):
        interrupted = self.capture(self.trials[0])
        description = json.loads(interrupted.read_text(encoding='utf-8'))
        interrupted.write_text(json.dumps(dict(description, capture_status='interrupted')), encoding='utf-8')
        retry = interrupted.with_name(interrupted.name.removesuffix('.metadata.json') + '.attempt-002.metadata.json')
        retry.write_text(json.dumps(description), encoding='utf-8')

        script = Path(__file__).resolve().parents[1] / 'sensing_experiment.py'
        completed = subprocess.run([
            sys.executable, '-X', 'utf8', '-B', str(script), 'capture-progress',
            '--schedule', str(self.schedule), '--captures', str(self.directory), '--fixture',
        ], capture_output=True, encoding='utf-8')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(report['counts'], {'ready': 1, 'missing': 95, 'needs_retry': 0})
        self.assertEqual(report['next_trial']['trial_id'], self.trials[1]['trial_id'])
        self.assertEqual(report['batches'][0]['counts']['ready'], 1)
        first = report['batches'][0]['trials'][0]
        self.assertEqual(Path(first['selected_manifest']), retry)
        self.assertEqual(len(first['rejected_attempts']), 1)

    def test_fixture_runs_all_splits_and_rsi_evaluation_without_persisting_models(self):
        for trial in self.trials:
            self.capture(trial)
        completed = self.run_report('--fixture')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(report['capture_source'], 'fixture')
        self.assertEqual(report['trials_by_split'], {
            'train': 36, 'calibration': 24, 'blind': 24, 'placement_challenge': 12,
        })
        self.assertEqual(report['csi']['models']['state_action_csi']['correct'], 24)
        self.assertLess(report['csi']['models']['target_state']['correct'], 24)
        self.assertEqual(report['csi']['paired']['visibility']['occluded']['count'], 12)
        self.assertEqual(report['trial_conditions_source'], 'frozen_schedule')
        self.assertEqual(report['trial_setup_source'], 'capture_metadata')
        self.assertEqual(report['ground_truth_source'], 'fixture')
        self.assertEqual(report['batch_setup']['round-08'], [
            {'board': 'fixture-board', 'channel': 6, 'distance_cm': 120, 'placement_notes': 'fixture',
             'firmware': None},
        ])
        self.assertEqual(report['rsi']['baseline_version'], 'state-action')
        self.assertEqual(set(report['rsi']['splits']), {'fixed', 'holdout', 'shadow'})
        self.assertFalse(list(self.directory.glob('*.sqlite')))

    def test_capture_source_cannot_mix_and_incomplete_report_cannot_create_registry(self):
        self.capture(self.trials[0])
        registry = self.directory / 'models.sqlite'
        measurement = self.run_report('--db', str(registry))
        self.assertNotEqual(measurement.returncode, 0)
        self.assertIn('capture source', measurement.stderr.lower())
        self.assertFalse(registry.exists())
        fixture = self.run_report('--fixture')
        self.assertNotEqual(fixture.returncode, 0)
        self.assertIn(self.trials[1]['trial_id'], fixture.stderr)

    def test_rejects_capture_that_differs_from_frozen_schedule(self):
        self.capture(dict(self.trials[0], visibility='unknown'))
        completed = self.run_report('--fixture')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('visibility', completed.stderr)

    def test_rejects_split_change_in_frozen_schedule(self):
        for trial in self.trials:
            self.capture(trial)
        path = self.directory / 'schedule.json'
        schedule = json.loads(path.read_text(encoding='utf-8'))
        schedule['trials'][0]['split'] = 'blind'
        path.write_text(json.dumps(schedule), encoding='utf-8')
        completed = self.run_report('--fixture')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('schedule', completed.stderr.lower())

    def test_formal_report_requires_capture_schedule_identity(self):
        self.capture(self.trials[0], source='esp_csi_serial', with_schedule=False)
        completed = self.run_report('--db', str(self.directory / 'models.sqlite'))
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('capture does not identify the frozen schedule', completed.stderr.lower())

    def test_formal_report_requires_recorded_setup_and_position_source(self):
        manifest = self.capture(self.trials[0], source='esp_csi_serial')
        original = json.loads(manifest.read_text(encoding='utf-8'))
        wrong_channel = dict(original, trial=dict(original['trial'], channel=True))
        wrong_label = dict(original, ground_truth_source='model_prediction')
        for description, expected in ((wrong_channel, 'channel'), (wrong_label, 'ground truth source')):
            with self.subTest(expected=expected):
                manifest.write_text(json.dumps(description), encoding='utf-8')
                completed = self.run_report()
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(expected, completed.stderr.lower())

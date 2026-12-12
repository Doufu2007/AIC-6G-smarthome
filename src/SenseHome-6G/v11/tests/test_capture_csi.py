import csv
import json
import queue
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import capture_csi
from sensing import observe_csi

from capture_csi import capture_serial
from sensing_experiment import capture_schedule
from sensing_runtime import PositionVerifier


class FakeSerial:
    def __init__(self, lines):
        self.lines = list(lines)
        self.closed = False
        self.in_waiting = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.closed = True

    def read(self, size):
        return self.lines.pop(0) if self.lines else b''


class FakeClock:
    def __init__(self):
        self.value = 0

    def __call__(self):
        value = self.value
        self.value += 0.05
        return value


class CaptureCsiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / 'trial.csv'
        self.trial = {
            'trial_id': 'study-open-001',
            'room': 'study',
            'board': 'ESP32-C6',
            'channel': 6,
            'distance_cm': 120,
            'placement_notes': 'TX by door, RX by window',
            'initial_state': 'closed',
            'action': 'open',
            'ground_truth_state': 'open',
            'visibility': 'occluded',
        }

    def test_serial_capture_entry_point_exists(self):
        with patch('sys.argv', [
            'capture_csi.py', '--port', 'COM7', '--output', str(self.output),
            '--trial-id', 'test', '--room', 'study', '--board', 'ESP32-C6',
            '--channel', '6', '--distance-cm', '120', '--placement-notes', 'fixed',
            '--initial-state', 'open', '--action', 'stop', '--visibility', 'occluded',
        ]), patch('capture_csi.capture_serial', return_value={}) as capture, patch('builtins.print'):
            capture_csi.main()
        self.assertEqual(capture.call_args.kwargs['trial']['ground_truth_state'], 'unknown')

    def test_scheduled_capture_populates_trial_and_output_from_frozen_plan(self):
        folder = self.output.parent
        plan = folder / 'schedule.json'
        rows = capture_schedule(seed=42, area='study', prefix='study')
        plan.write_text(json.dumps(dict(mode='planned_schedule', seed=42, prefix='study', trials=rows)),
                        encoding='utf-8')
        selected = next(trial for trial in rows if trial['stop_early'])
        with patch('sys.argv', [
            'capture_csi.py', '--port', 'COM7', '--schedule', str(plan), '--capture-root', str(folder),
            '--trial-id', selected['trial_id'], '--board', 'ESP32-C6', '--channel', '6',
            '--distance-cm', '120', '--placement-notes', 'fixed',
        ]), patch('capture_csi.capture_serial', return_value={}) as capture, patch('builtins.print'):
            capture_csi.main()
        self.assertEqual(capture.call_args.args[1], folder / selected['batch'] / (selected['trial_id'] + '.csv'))
        self.assertEqual(capture.call_args.kwargs['trial']['initial_state'], selected['initial_state'])
        self.assertEqual(capture.call_args.kwargs['trial']['action'], selected['action'])
        self.assertEqual(capture.call_args.kwargs['trial']['visibility'], selected['visibility'])
        self.assertEqual(capture.call_args.kwargs['schedule']['condition'], selected['condition'])
        self.assertEqual(len(capture.call_args.kwargs['schedule']['sha256']), 64)

    def test_retry_uses_a_new_output_and_preserves_interrupted_attempt(self):
        folder = self.output.parent
        plan = folder / 'schedule.json'
        rows = capture_schedule(seed=42, area='study')
        plan.write_text(json.dumps(dict(mode='planned_schedule', seed=42, trials=rows)), encoding='utf-8')
        first = folder / 'round-01' / 'round-01-01.csv'
        first.parent.mkdir()
        first.write_text('interrupted raw data\n', encoding='utf-8')
        with patch('sys.argv', [
            'capture_csi.py', '--port', 'COM7', '--schedule', str(plan), '--capture-root', str(folder),
            '--trial-id', 'round-01-01', '--board', 'ESP32-C6', '--channel', '6',
            '--distance-cm', '120', '--placement-notes', 'fixed', '--retry',
        ]), patch('capture_csi.capture_serial', return_value={}) as capture, patch('builtins.print'):
            capture_csi.main()
        self.assertEqual(capture.call_args.args[1], first.with_name('round-01-01.attempt-002.csv'))
        self.assertEqual(first.read_text(encoding='utf-8'), 'interrupted raw data\n')

    def test_captures_raw_frames_and_aligned_timestamps_and_trial_labels(self):
        serial = FakeSerial([
            b'UART log noise\r\n',
            b'CSI_DATA,7,AA:BB:CC:DD:EE:FF,-30,11,-96,32,4,11,0,47,0,4,0,\"[0,20,0,4]\"\r\n',
            b'CSI_DATA,8,AA:BB:CC:DD:EE:FF,-30,11,-96,32,4,11,0,47,0,4,0,\"[0,28,0,4]\"\r\n',
        ])
        markers = queue.Queue()
        moment = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)

        def mark_trial():
            markers.put(dict(kind='action_started', monotonic=0.22,
                             captured_at_utc='2026-11-26T10:00:00.220000+00:00'))
            markers.put(dict(kind='ground_truth_observed', monotonic=0.27, state='partial',
                             captured_at_utc='2026-11-26T10:00:00.270000+00:00'))

        result = capture_serial(
            'COM7', self.output, trial=self.trial, duration_seconds=0.3,
            serial_factory=lambda port, baudrate, timeout: serial,
            clock=FakeClock(),
            wall_clock=lambda: moment,
            action_prompt_seconds=0.14,
            marker_source=markers,
            prompt_callback=mark_trial,
        )
        sidecar = self.output.with_name('trial.timestamps.csv')
        metadata = self.output.with_name('trial.metadata.json')
        raw_lines = self.output.read_text(encoding='utf-8').splitlines()
        with sidecar.open(encoding='utf-8', newline='') as timing_file:
            timestamps = list(csv.DictReader(timing_file))
        description = json.loads(metadata.read_text(encoding='utf-8'))

        self.assertEqual(result['frame_count'], 2)
        self.assertTrue(serial.closed)
        self.assertEqual(len(raw_lines), 2)
        self.assertTrue(all(line.startswith('CSI_DATA,') for line in raw_lines))
        replay = observe_csi(raw_lines, min_frames=2, motion_threshold=1)
        self.assertEqual(replay['source'], 'esp_csi_csv')
        self.assertEqual(replay['quality']['valid_frames'], 2)
        self.assertEqual([row['sequence'] for row in timestamps], ['7', '8'])
        self.assertEqual(timestamps[0]['captured_at_utc'], moment.isoformat())
        self.assertEqual(description['trial'], dict(self.trial, ground_truth_state='partial'))
        self.assertEqual(self.trial['ground_truth_state'], 'open')
        self.assertEqual(description['serial_port'], 'COM7')
        self.assertEqual(description['baudrate'], 115200)
        self.assertEqual(description['source'], 'fixture')
        self.assertEqual(description['ground_truth_source'], 'fixture')
        self.assertEqual(description['capture_status'], 'complete')
        self.assertEqual(description['label_status'], 'complete')
        self.assertEqual([event['kind'] for event in description['events']],
                         ['action_prompted', 'action_started', 'ground_truth_observed'])
        self.assertEqual(description['events'][-1]['state'], 'partial')
        self.assertEqual([row['phase'] for row in timestamps], ['baseline', 'action'])

    def test_fresh_encoder_reply_becomes_the_recorded_position_marker(self):
        action_utc = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
        monotonic = 100.0

        def advance(seconds):
            nonlocal monotonic
            monotonic += seconds

        def now():
            return action_utc + timedelta(seconds=monotonic - 100)

        readings = iter([-1, 0.05])

        def read_sensor(entity, _timeout):
            updated = action_utc + timedelta(seconds=2 + next(readings))
            return {'entity_id': entity, 'state': '37.5', 'last_reported': updated.isoformat(),
                    'attributes': {'unit_of_measurement': '%'}}

        position = PositionVerifier({'study': 'sensor.encoder'}, read_sensor)

        class TestVerifier:
            def verify(self, observation, *, deadline):
                return position.verify(observation, now=now(), deadline=deadline)

        with patch('capture_csi.time.monotonic', side_effect=lambda: monotonic), \
                patch('capture_csi.time.sleep', side_effect=advance):
            result = capture_csi.read_position_marker(TestVerifier(), 'study', 100, action_utc, 2)
        self.assertEqual(result['kind'], 'ground_truth_observed')
        self.assertEqual(result['position_pct'], 37.5)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['monotonic'], 102.05)
        self.assertEqual(result['captured_at_utc'], '2026-11-26T10:00:02.050000+00:00')

    def test_reassembles_uart_line_split_across_timeouts(self):
        parts = [
            b'CSI_DATA,7,AA:BB:CC:DD:EE:FF,-30,11,-96,32,4,6,0,47,0,4,0,',
            b'',
            b'"[0,20,0,4]"\r\n',
            b'CSI_DATA,8,partial line',
        ]
        serial = FakeSerial(parts)
        result = capture_serial(
            'COM7', self.output, trial=self.trial, duration_seconds=1,
            serial_factory=lambda *args, **kwargs: serial, clock=FakeClock(),
            action_prompt_seconds=0.4, prompt_callback=lambda: None,
        )
        self.assertEqual(result['frame_count'], 1)
        self.assertEqual(result['label_status'], 'incomplete')
        self.assertEqual(observe_csi(self.output.read_text(encoding='utf-8').splitlines())
                         ['quality']['valid_frames'], 1)

    def test_interrupted_capture_writes_manifest_and_preserves_partial_frames(self):
        class BrokenSerial(FakeSerial):
            def read(self, size):
                if self.lines:
                    return self.lines.pop(0)
                raise OSError('USB disconnected')

        serial = BrokenSerial([
            b'CSI_DATA,7,AA:BB:CC:DD:EE:FF,-30,11,-96,32,4,6,0,47,0,4,0,\"[0,20,0,4]\"\r\n'
        ])
        with self.assertRaisesRegex(OSError, 'USB disconnected'):
            capture_serial(
                'COM7', self.output, trial=self.trial, duration_seconds=1,
                serial_factory=lambda port, baudrate, timeout: serial,
                clock=FakeClock(), wall_clock=lambda: datetime(2026, 11, 26, tzinfo=timezone.utc),
                action_prompt_seconds=0.2, prompt_callback=lambda: None,
            )
        metadata = json.loads(self.output.with_name('trial.metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(metadata['capture_status'], 'interrupted')
        self.assertEqual(metadata['error_type'], 'OSError')
        self.assertEqual(metadata['frame_count'], 1)
        self.assertEqual(len(self.output.read_text(encoding='utf-8').splitlines()), 1)

    def test_zero_frames_are_reported_as_no_data(self):
        serial = FakeSerial([b'UART boot log\r\n'])
        result = capture_serial(
            'COM7', self.output, trial=self.trial, duration_seconds=0.3,
            serial_factory=lambda *args, **kwargs: serial, clock=FakeClock(),
            action_prompt_seconds=0.1, prompt_callback=lambda: None,
        )
        self.assertEqual(result['frame_count'], 0)
        self.assertEqual(result['capture_status'], 'no_data')
        recorded = json.loads(self.output.with_name('trial.metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(recorded['capture_status'], 'no_data')

    def test_rejects_bad_trial_and_duration_before_opening_serial(self):
        called = []

        def factory(*args, **kwargs):
            called.append(True)
            return FakeSerial([])

        with self.assertRaises(ValueError):
            capture_serial('COM7', self.output, trial=self.trial, duration_seconds=0,
                           serial_factory=factory)
        self.assertEqual(called, [])

        invalid = dict(self.trial, action='turn_fan_on')
        with self.assertRaises(ValueError):
            capture_serial('COM7', self.output, trial=invalid, duration_seconds=1,
                           serial_factory=factory)
        self.assertEqual(called, [])


if __name__ == '__main__':
    unittest.main()

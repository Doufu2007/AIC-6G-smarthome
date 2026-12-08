from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from stream_csi import collect_window, write_observation
from test_sensing import sample


class CaptureStreamTests(unittest.TestCase):
    def test_streams_complete_lines_and_exports_only_summary(self):
        frames = '\n'.join(sample(i, [0, 4, 0, 4]) for i in range(4)) + '\n'
        stream = iter([frames[:95].encode(), frames[95:].encode(), b''])
        clock = iter([0.0, 0.3, 0.5, 0.7, 1.0])
        result = collect_window(lambda _: next(stream), area='study', window_seconds=1,
                                clock=lambda: next(clock),
                                wall_clock=lambda: datetime(2026, 12, 8, tzinfo=timezone.utc))
        self.assertEqual((result['area_id'], result['status'], result['source']), ('study', 'quiet', 'live'))
        self.assertEqual(result['quality']['valid_frames'], 4)
        self.assertNotIn('CSI_DATA', json.dumps(result))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'study.json'
            write_observation(path, result)
            write_observation(path, dict(result, status='missing'))
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['status'], 'missing')
            self.assertEqual(list(Path(root).iterdir()), [path])

    def test_empty_window_stays_missing(self):
        clock = iter([0.0, 0.5, 1.0])
        result = collect_window(lambda _: b'', area='study', window_seconds=1, clock=lambda: next(clock))
        self.assertEqual(result['status'], 'missing')
        self.assertIsNone(result['motion_score'])

    def test_action_window_has_same_time_base_at_start_and_end(self):
        frames = ('\n'.join(sample(i, [0, 4, 0, 4]) for i in range(4)) + '\n').encode()
        chunks = iter([frames, b''])
        clock = iter((0.0, 0.1, 0.5, 2.0))
        stamp = datetime(2026, 12, 8, tzinfo=timezone.utc)
        result = collect_window(lambda _: next(chunks), area='study', window_seconds=2,
                                clock=lambda: next(clock), wall_clock=lambda: stamp,
                                action=('closed', 'open'))
        self.assertEqual(result['action_context'], {
            'initial_state': 'closed', 'action': 'open',
            'started_at': '2026-12-08T00:00:00+00:00', 'window_seconds': 2,
        })
        self.assertEqual(result['observed_at'], '2026-12-08T00:00:02+00:00')

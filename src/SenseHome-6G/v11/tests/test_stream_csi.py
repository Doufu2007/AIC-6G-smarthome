from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from stream_csi import cover_action_marker, collect_window, main, write_observation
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

    def test_only_fresh_home_assistant_motion_generates_a_window_marker(self):
        received = datetime(2026, 12, 9, tzinfo=timezone.utc)
        before = {'entity_id': 'cover.study', 'state': 'closed'}
        after = {'entity_id': 'cover.study', 'state': 'opening',
                 'last_changed': '2026-12-08T23:59:59.880000+00:00'}
        marker = cover_action_marker('cover.study', before, after, received, 5.0)
        self.assertEqual((marker.initial_state, marker.action), ('closed', 'open'))
        self.assertEqual(marker.started_at.isoformat(), after['last_changed'])
        self.assertAlmostEqual(marker.monotonic_start, 4.88)
        self.assertIsNone(cover_action_marker('cover.other', before, after, received, 5.0))
        self.assertIsNone(cover_action_marker('cover.study', before, dict(after, state='open'), received, 5.0))
        self.assertIsNone(cover_action_marker('cover.study', dict(before, state='opening'), after, received, 5.0))
        self.assertIsNone(cover_action_marker('cover.study', before, after,
                                             received.replace(second=1), 6.0))

    def test_measured_home_assistant_window_uses_marker_time(self):
        received = datetime(2026, 12, 9, tzinfo=timezone.utc)
        before = {'entity_id': 'cover.study', 'state': 'closed'}
        after = {'entity_id': 'cover.study', 'state': 'opening', 'last_changed': received.isoformat()}
        marker = cover_action_marker('cover.study', before, after, received, 4.0)
        clock = iter([4.02, 4.02, 4.1, 6.0])
        result = collect_window(lambda _: b'', area='study', window_seconds=2, marker=marker,
                                clock=lambda: next(clock))
        self.assertEqual(result['observed_at'], '2026-12-09T00:00:02+00:00')
        self.assertEqual(result['action_context']['marker_source'], 'home_assistant_motion_transition')
        self.assertEqual(result['action_context']['capture_lag_ms'], 20.0)

    def test_cli_starts_uart_window_from_matching_ha_state_change(self):
        def publish_events(stop, _on_snapshot, _on_error):
            for entity in ('cover.other', 'cover.study'):
                registry.on_state_change({'entity_id': entity, 'state': 'closed'}, {
                    'entity_id': entity, 'state': 'opening',
                    'last_changed': datetime.now(timezone.utc).isoformat(),
                    'context': {'id': 'ha-action-context'},
                })
            stop.wait(1)

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'study.json'
            argv = ['stream_csi.py', '--port', 'COM7', '--area', 'study', '--output', str(path),
                    '--ha-url', 'http://127.0.0.1:8123', '--cover-entity', 'cover.study', '--once']
            serial = MagicMock()
            with (patch.dict(sys.modules, {'serial': SimpleNamespace(Serial=serial)}),
                  patch('sys.argv', argv), patch.dict('os.environ', {'SENSEHOME_HA_TOKEN': 'fixture'}),
                  patch('ha_registry.HomeAssistantRegistry') as registry_factory,
                  patch('stream_csi.collect_window', return_value={'source': 'live', 'action_context': {}}) as collect):
                registry = registry_factory.return_value
                registry.run.side_effect = publish_events
                main()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'source': 'live', 'action_context': {
                'cover_entity': 'cover.study', 'platform_context_id': 'ha-action-context',
            }})
            marker = collect.call_args.kwargs['marker']
            self.assertEqual((marker.initial_state, marker.action), ('closed', 'open'))
            serial.return_value.__enter__.return_value.reset_input_buffer.assert_called_once()

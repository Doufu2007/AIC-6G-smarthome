from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sensing_runtime import PositionVerifier, cover_receipt_feedback, sensing_report, select_observation
from test_sensing import sample
from test_rsi import trial
from rsi import ModelRegistry
from web_demo import DemoApp


class SensingRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.capture = self.root / 'quiet.csv'
        self.capture.write_text('\n'.join(sample(i, [0, 4, 0, 4]) for i in range(4)), encoding='utf-8')

    def test_live_shadow_compares_readings_and_deduplicates_across_restart(self):
        from sensing_runtime import collect_shadow_window

        registry = ModelRegistry(self.root / 'versions.sqlite')
        training = [trial('train1', 'motion', 'open'), trial('train2', 'motion', 'open'),
                    trial('train3', 'quiet', 'closed')]
        registry.initialize('study', 'baseline', training, operator='reviewer')
        registry.evaluate('study', 'candidate', training, [trial('fixed', 'motion', 'open')],
                          [trial('holdout', 'quiet', 'closed')], [trial('shadow', 'quiet', 'closed')],
                          max_model_ms=100)
        end = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
        source = self.root / 'study.json'
        observation = dict(
            source='live', status='quiet', area_id='study', observed_at=end.isoformat(),
            quality=dict(valid_frames=8, discarded_frames=0, valid_ratio=1),
            action_context=dict(initial_state='closed', action='open', window_seconds=2,
                                started_at=(end - timedelta(seconds=2)).isoformat(),
                                marker_source='home_assistant_motion_transition', capture_lag_ms=20),
        )
        source.write_text(json.dumps(observation), encoding='utf-8')
        reference_time = end + timedelta(seconds=1)

        def read(entity, _timeout):
            return dict(entity_id=entity, state='0', last_reported=reference_time.isoformat(),
                        attributes={'unit_of_measurement': '%'})

        verifier = PositionVerifier({'study': 'sensor.encoder'}, read)
        self.assertIsNone(collect_shadow_window(registry, source, 'study', 'candidate', verifier, now=end))
        receipt = collect_shadow_window(registry, source, 'study', 'candidate', verifier, now=reference_time)
        self.assertEqual(receipt['reference']['reference_state'], 'closed')
        self.assertEqual(receipt['baseline']['predicted_state'], 'open')
        self.assertEqual(receipt['candidate']['predicted_state'], 'closed')
        self.assertEqual(receipt['observation']['action_context']['capture_lag_ms'], 20)
        restarted = ModelRegistry(registry.path)
        self.assertIsNone(collect_shadow_window(restarted, source, 'study', 'candidate', verifier,
                                               now=reference_time))
        summary, = restarted.shadow_report('study', 'candidate', include_windows=True)
        self.assertEqual((summary['windows'], summary['labeled'], summary['candidate_only_correct']), (1, 1, 1))
        self.assertEqual(summary['rows'][0]['reference']['reference_observed_at'], reference_time.isoformat())
        missing_end = end + timedelta(seconds=10)
        observation.update(status='missing', observed_at=missing_end.isoformat(),
                           quality=dict(valid_frames=0, discarded_frames=0, valid_ratio=0))
        observation['action_context']['started_at'] = (missing_end - timedelta(seconds=2)).isoformat()
        source.write_text(json.dumps(observation), encoding='utf-8')
        missing = collect_shadow_window(restarted, source, 'study', 'candidate', verifier,
                                        now=missing_end + timedelta(seconds=3))
        self.assertEqual(missing['reference']['status'], 'reference_unavailable')
        from sensing_shadow import main

        export = io.StringIO()
        with redirect_stdout(export):
            main(['--db', str(registry.path), '--area', 'study', '--version', 'candidate',
                  'report', '--include-windows'])
        exported, = json.loads(export.getvalue())['revisions']
        self.assertEqual((exported['windows'], exported['labeled'], exported['missing_csi'],
                          exported['missing_reference']), (2, 1, 1, 1))
        restarted.promote('study', 'candidate', operator='reviewer')
        restarted.rollback('study', operator='reviewer', reason='fixture')
        self.assertFalse(restarted.record_shadow_window('study', 'candidate', receipt['revision'], receipt))
        self.assertEqual(restarted.shadow_report('study', 'candidate')[0]['revision'], 0)

    def test_replay_is_used_for_the_matching_demo_room_in_web_and_mcp(self):
        app = DemoApp(self.root, 'operator', 'tool', csi_csv=self.capture, csi_room='卧室')
        incident = app.care.create_event('sos-replay', area_id='卧室')
        expected = app.advise_care_incident(incident['id'])['csi_summary']
        self.assertEqual((expected['status'], expected['source']), ('quiet', 'replay'))
        payload = app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'sensehome_get_care_incidents', 'arguments': {'incident_id': incident['id']}},
        }, 'tool', 'tool')
        self.assertEqual(payload['result']['structuredContent']['advisory']['csi_summary'], expected)
        self.assertEqual(app.dispatch('GET', '/api/v1/sensing', {}, {}, 'operator', 'operator')['csi']['replay']['source'],
                         'replay')

    def test_replay_from_another_room_is_never_reported_as_a_real_observation(self):
        report = sensing_report(replay=self.capture, replay_area='书房', demo=False)
        self.assertEqual(select_observation(report, '书房')['status'], 'unknown')
        self.assertEqual(select_observation(report, '卧室')['status'], 'unknown')
        self.assertNotIn('motion', report['csi'])

    def test_live_requires_room_and_fresh_timestamp(self):
        now = datetime.now(timezone.utc)
        quiet = {
            'area_id': '书房', 'source': 'live', 'status': 'quiet',
            'quality': {'valid_frames': 8}, 'observed_at': now.isoformat(),
        }
        report = {'mode': 'local_sensing', 'csi': {'stream': quiet}}
        self.assertEqual(select_observation(report, '书房', now=now)['status'], 'quiet')
        self.assertEqual(select_observation(report, '卧室', now=now)['status'], 'unknown')
        expired = select_observation(report, '书房', now=now + timedelta(seconds=31))
        self.assertEqual((expired['status'], expired['observation_status']), ('unknown', 'stale'))

    def test_csi_feedback_only_uses_the_matching_cover_command(self):
        now = datetime.now(timezone.utc)
        context = {'cover_entity': 'cover.study', 'platform_context_id': 'ha-command-a',
                   'marker_source': 'home_assistant_motion_transition',
                   'started_at': (now - timedelta(seconds=2)).isoformat()}
        evidence = {'area_id': 'study', 'source': 'live', 'observed_at': now.isoformat(),
                    'action_context': context, 'predicted_state': 'closed',
                    'position_verification': {'status': 'conflict', 'position_pct': 50}}
        report = {'wm': {'predictions': [evidence]}}
        step = {'entity_id': 'cover.study', 'service': 'cover.close_cover', 'data': {},
                'platform_context_id': 'ha-command-a', 'dispatched_at': (now - timedelta(seconds=3)).timestamp()}
        self.assertEqual(cover_receipt_feedback(step, report, 'study')['status'], 'position_mismatch')
        for updates in ({'platform_context_id': 'ha-command-b'}, {'entity_id': 'cover.other'},
                        {'dispatched_at': now.timestamp()}):
            self.assertIsNone(cover_receipt_feedback({**step, **updates}, report, 'study'))

    def test_live_window_uses_committed_room_model_for_read_only_prediction(self):
        now = datetime.now(timezone.utc)
        context = {'initial_state': 'closed', 'action': 'open', 'window_seconds': 2.0,
                   'started_at': (now - timedelta(seconds=2)).isoformat()}
        observation = {'area_id': 'study', 'source': 'live', 'status': 'quiet', 'action_context': context,
                       'quality': {'valid_frames': 8, 'discarded_frames': 0, 'valid_ratio': 1.0},
                       'observed_at': now.isoformat()}
        observation_file = self.root / 'live.json'
        observation_file.write_text(json.dumps(observation), encoding='utf-8')
        store = self.root / 'versions.sqlite'
        registry = ModelRegistry(store)
        training = [trial('train1', 'motion', 'open'), trial('train2', 'motion', 'open'),
                    trial('train3', 'quiet', 'closed')]
        registry.initialize('study', 'baseline', training, operator='reviewer')
        registry.evaluate('study', 'candidate', training, [trial('fixed', 'motion', 'open')],
                          [trial('hold1', 'quiet', 'closed')], [trial('shadow1', 'quiet', 'closed')],
                          max_model_ms=100)
        registry.promote('study', 'candidate', operator='reviewer')

        app = DemoApp(self.root, 'operator', 'tool', csi_observations=observation_file, csi_versions=store)
        report = app.sensing_report()
        self.assertEqual(report['wm']['predictions'][0]['model_version'], 'candidate')
        self.assertEqual(report['wm']['predictions'][0]['predicted_state'], 'closed')
        with patch('web_demo.HAClient') as mocked:
            client = mocked.return_value
            client.get_states.return_value = []
            client.get_state_with_timeout.return_value = {
                'entity_id': 'sensor.study_encoder', 'state': '100', 'last_updated': now.isoformat(),
                'attributes': {'unit_of_measurement': '%'},
            }
            local = DemoApp(self.root / 'ha', 'operator', 'tool', ha_url='http://127.0.0.1:8123',
                            ha_token='fixture', csi_observations=observation_file, csi_versions=store,
                            csi_position_sensors={'study': 'sensor.study_encoder'})
            mcp = local.dispatch('POST', '/mcp', {}, {
                'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                'params': {'name': 'sensehome_get_sensing_status', 'arguments': {}},
            }, 'tool', 'tool')
            client.get_state_with_timeout.assert_not_called()
            self.assertNotIn('position_verification',
                             mcp['result']['structuredContent']['wm']['predictions'][0])
            report = local.dispatch('GET', '/api/v1/sensing', {}, {}, 'operator', 'operator')
            verification = report['wm']['predictions'][0]['position_verification']
            self.assertEqual(verification['status'], 'conflict')
            client.get_state_with_timeout.assert_called_once()
            client.call_service.assert_not_called()
        registry.rollback('study', operator='reviewer', reason='trial done')
        self.assertEqual(app.sensing_report()['wm']['predictions'][0]['model_version'], 'baseline')

    def test_physical_position_conflict_is_read_only_and_not_queried_again(self):
        now = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
        captured = (now - timedelta(seconds=1)).isoformat()
        calls = []

        def get_position(entity_id, timeout):
            calls.append((entity_id, timeout))
            return {'entity_id': entity_id, 'state': '100', 'last_updated': now.isoformat(),
                    'attributes': {'unit_of_measurement': '%'}}

        verifier = PositionVerifier({'study': 'sensor.study_encoder'}, get_position)
        result = {'source': 'live', 'area_id': 'study', 'observed_at': captured,
                  'predicted_state': 'closed', 'confidence': 0.9}
        first = verifier.verify(result, now=now)
        self.assertEqual(first['status'], 'conflict')
        self.assertEqual(first['reference_state'], 'open')
        self.assertEqual(verifier.verify(result, now=now), first)
        self.assertEqual(calls, [('sensor.study_encoder', 0.5)])
        self.assertNotIn('entity_id', first)
        self.assertEqual(result['predicted_state'], 'closed')

    def test_low_confidence_uses_only_fresh_independent_reference(self):
        now = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
        captured = (now - timedelta(seconds=1)).isoformat()
        reading = {'entity_id': 'sensor.study_encoder', 'state': '24',
                   'last_updated': (now - timedelta(seconds=2)).isoformat(),
                   'attributes': {'unit_of_measurement': '%'}}

        def get_position(_entity_id, _timeout):
            return reading

        result = {'source': 'live', 'area_id': 'study', 'observed_at': captured,
                  'predicted_state': 'open', 'confidence': 0.55}
        stale = PositionVerifier({'study': 'sensor.study_encoder'}, get_position).verify(result, now=now)
        self.assertEqual(stale['status'], 'reference_unavailable')
        reading['last_updated'] = now.isoformat()
        verifier = PositionVerifier({'study': 'sensor.study_encoder'}, get_position)
        fresh = verifier.verify(result, now=now)
        self.assertEqual((fresh['status'], fresh['reference_state']), ('reference_only', 'partial'))
        self.assertIsNone(verifier.verify(dict(result, area_id='bedroom'), now=now))
        self.assertIsNone(verifier.verify(dict(result, source='replay'), now=now))

    def test_position_verification_requires_independent_sensor_contract(self):
        with self.assertRaises(ValueError):
            PositionVerifier({'study': 'binary_sensor.study'}, lambda *_: {})
        with self.assertRaises(ValueError):
            PositionVerifier({'study': 'sensor.same', 'bedroom': 'sensor.same'}, lambda *_: {})

    def test_reference_can_arrive_after_first_poll_within_the_window(self):
        end = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
        reading = {'entity_id': 'sensor.study_encoder', 'state': '100',
                   'last_reported': (end + timedelta(seconds=1)).isoformat(),
                   'attributes': {'unit_of_measurement': '%'}}
        verifier = PositionVerifier({'study': 'sensor.study_encoder'}, lambda *_: reading)
        result = {'source': 'live', 'area_id': 'study', 'observed_at': end.isoformat(),
                  'predicted_state': 'closed', 'confidence': 0.9}
        self.assertEqual(verifier.verify(result, now=end)['status'], 'reference_unavailable')
        self.assertEqual(verifier.verify(result, now=end + timedelta(seconds=1))['status'], 'conflict')

    def test_sensing_status_does_not_run_rollback_and_background_does(self):
        app = DemoApp(self.root, 'operator', 'tool')
        app.csi_auto_rollback = True
        with patch('web_demo.sensing_report', return_value={}) as report:
            app.dispatch('GET', '/api/v1/sensing', {}, {}, 'operator', 'operator')
            self.assertFalse(report.call_args.kwargs['runtime_rollback'])
            with patch('threading.Event.wait', side_effect=[False, True]) as stop_wait:
                from threading import Event
                app.background_sensing(Event())
            self.assertEqual(stop_wait.call_count, 2)
            self.assertTrue(report.call_args.kwargs['runtime_rollback'])

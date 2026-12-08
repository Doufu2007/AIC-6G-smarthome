from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest

from sensing_runtime import sensing_report, select_observation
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
        registry.rollback('study', operator='reviewer', reason='trial done')
        self.assertEqual(app.sensing_report()['wm']['predictions'][0]['model_version'], 'baseline')

"""Contract and evidence tests. No cloud endpoint or credentials required."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_agentarts import match_read, verify_agentarts_runtime, DEFAULT_PROBE_QUERY


class CorrelationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        states = [['binary_sensor.front_door', 'off'], ['sensor.living_temperature', '24']]
        self.event = dict(at=self.now.isoformat(), read_id='0123456789', states=states,
                          method='tools/call', tool='sensehome_get_device_state', error=False, writes=0)
        self.result = dict(result_kind='read_only_report', actions=[], read_id='0123456789',
                           checklist={'observations': [dict(entity_id=k, state=v) for k, v in states]})

    def test_fresh_only(self):
        for changes in ({'writes': 1}, {'error': True}, {'at': (self.now - timedelta(minutes=5)).isoformat()},
                        {'tool': 'other'}, {'states': []}, {'read_id': 'deadbeef00'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                match_read(self.result, [dict(self.event, **changes)], self.now, self.now)
        with self.assertRaises(ValueError):
            match_read(self.result, [self.event, self.event], self.now, self.now)

    def test_agent_payload_and_fresh_event(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'test.jsonl'
            path.write_text(json.dumps(self.event) + '\n')
            def transport(request, timeout):
                self.assertEqual(json.loads(request.data), {'query': DEFAULT_PROBE_QUERY})
                self.assertRegex(request.get_header('X-hw-agentarts-session-id'), r'^[a-f0-9]{32}$')
                self.event['at'] = datetime.now(timezone.utc).isoformat()
                with path.open('a') as stream:
                    print(json.dumps(self.event), file=stream)
                return 200, {'x-request-id': 'test-request'}, 'OK', json.dumps(self.result).encode()
            with patch('agentarts.request_response', side_effect=transport):
                report = verify_agentarts_runtime('https://example.invalid/test', 'dummy-test',
                                                  agent=True, events_file=path)
            self.assertTrue(report['gateway_match']['matched'])
            self.assertEqual(report['runtime_response']['provider_trace_id'], 'test-request')
            self.assertNotIn('dummy-test', json.dumps(report))

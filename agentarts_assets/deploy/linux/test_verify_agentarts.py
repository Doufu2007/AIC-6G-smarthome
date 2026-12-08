import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch


LINUX_DEPLOY_DIR = Path(__file__).resolve().parent
if str(LINUX_DEPLOY_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DEPLOY_DIR))

import verify_agentarts


class VerifyAgentArtsTests(unittest.TestCase):
    def test_verify_agentarts_accepts_valid_readonly_report_and_hides_secret(self):
        secret = 'super-secret-runtime-key-12345'

        class FakeWorkflow:
            def __init__(self, url, key, *, result_path='proposal', timeout=20):
                self.last_trace = {}

            def __call__(self, query, context):
                self.last_trace = {
                    'session_id': 'sess_abc123',
                    'endpoint_host': 'agentarts.example.huaweicloud.com',
                    'response_format': 'sse',
                    'resolved_path': 'outputs.proposal',
                    'elapsed_ms': 420.5,
                }
                return {
                    'result_kind': 'read_only_report',
                    'agent_role': 'inspection-agent',
                    'actions': [],
                    'rule_refs': ['RULE-003'],
                    'reason': '只读核查完成',
                    'checklist': {'observations': [
                        {'entity_id': 'binary_sensor.front_door'},
                        {'entity_id': 'sensor.living_temperature'},
                    ]},
                }

        report = verify_agentarts.verify_agentarts_runtime(
            'https://agentarts.example.huaweicloud.com/v1/run',
            secret,
            workflow_factory=FakeWorkflow,
        )
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['response_format'], 'sse')
        self.assertEqual(report['resolved_path'], 'outputs.proposal')
        self.assertEqual(report['recommended_env'], 'AGENTARTS_RESULT_PATH=outputs.proposal')
        self.assertEqual(report['actions_count'], 0)
        self.assertEqual(report['observation_ids'], ['binary_sensor.front_door', 'sensor.living_temperature'])
        self.assertNotIn(secret, json.dumps(report))

    def test_verify_agentarts_rejects_unexpected_actions_on_readonly_probe(self):
        class UnsafeWorkflow:
            last_trace = {}

            def __init__(self, url, key, *, result_path='proposal', timeout=20):
                pass

            def __call__(self, query, context):
                return {
                    'result_kind': 'proposal',
                    'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}],
                    'reason': '越权生成动作',
                }

        with self.assertRaisesRegex(ValueError, 'expected 0 actions'):
            verify_agentarts.verify_agentarts_runtime(
                'https://agentarts.example.huaweicloud.com/v1/run',
                'runtime-key',
                workflow_factory=UnsafeWorkflow,
            )

    def test_verify_agentarts_requires_both_url_and_key(self):
        with self.assertRaisesRegex(ValueError, 'AGENTARTS_WORKFLOW_URL'):
            verify_agentarts.verify_agentarts_runtime('', 'runtime-key')

    def test_readonly_probe_rejects_clarification_missing_actions_and_missing_observations(self):
        cases = (
            ({'result_kind': 'clarification', 'actions': []}, 'read_only_report'),
            ({'result_kind': 'read_only_report', 'actions': {}}, 'must be a list'),
            ({'result_kind': 'read_only_report'}, 'must be a list'),
            ({'result_kind': 'read_only_report', 'actions': [], 'checklist': {
                'observations': [{'entity_id': 'sensor.living_temperature'}]
            }}, 'binary_sensor.front_door'),
        )
        for response, message in cases:
            with self.subTest(response=response):
                def factory(*args, **kwargs):
                    return lambda *_: response

                with self.assertRaisesRegex(ValueError, message):
                    verify_agentarts.verify_agentarts_runtime('https://example.test/run', 'runtime-key',
                                                              workflow_factory=factory)

    def test_probe_output_does_not_echo_remote_http_reason(self):
        stderr = io.StringIO()
        remote_error = HTTPError('https://example.test/run', 401, 'remote-sensitive-echo', {}, None)
        with (patch.dict('os.environ', {'AGENTARTS_WORKFLOW_URL': 'https://example.test/run',
                                        'AGENTARTS_RUNTIME_KEY': 'test-runtime-key'}),
              patch.object(verify_agentarts, 'verify_agentarts_runtime', side_effect=remote_error),
              contextlib.redirect_stderr(stderr)):
            self.assertEqual(verify_agentarts.main([]), 1)
        self.assertIn('HTTP 401', stderr.getvalue())
        self.assertNotIn('remote-sensitive-echo', stderr.getvalue())


if __name__ == '__main__':
    unittest.main()

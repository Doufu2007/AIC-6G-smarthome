import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ASSETS_DIR = Path(__file__).resolve().parents[1]
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import capture_evidence
import run_ablation


class AblationAndEvidenceTests(unittest.TestCase):
    def test_real_code_ablation_reports_honest_local_scope_and_positive_delta(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_json, old_md = run_ablation.ABLATION_JSON, run_ablation.ABLATION_MD
            try:
                run_ablation.ABLATION_JSON = Path(tmpdir) / 'ablation.json'
                run_ablation.ABLATION_MD = Path(tmpdir) / 'ablation.md'
                report = run_ablation.run_ablation()
                summary = report['summary']
                self.assertEqual(summary['total_cases'], 50)
                self.assertEqual(summary['upgraded_v11_1_passed'], 50)
                self.assertGreater(summary['delta_cases'], 0)
                self.assertEqual(summary['scope']['agentarts_invoked'], False)
                self.assertEqual(summary['scope']['maas_invoked'], False)
                self.assertEqual(summary['scope']['physical_devices'], False)
                md = run_ablation.ABLATION_MD.read_text(encoding='utf-8')
                self.assertIn('未调用华为云 AgentArts/MaaS', md)
            finally:
                run_ablation.ABLATION_JSON, run_ablation.ABLATION_MD = old_json, old_md

    def test_local_evidence_bundle_passes_all_six_scenarios_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle = capture_evidence.capture_local()
            self.assertTrue(bundle['all_passed'])
            self.assertEqual(len(bundle['scenarios']), 6)
            self.assertFalse(bundle['agentarts_invoked'])
            self.assertFalse(bundle['physical_devices'])
            self.assertEqual(bundle['mcp_security_posture']['actuator_execution_tools'], 0)
            json_path, md_path = capture_evidence.write_bundle(bundle, Path(tmpdir))
            raw_text = json_path.read_text(encoding='utf-8') + md_path.read_text(encoding='utf-8')
            self.assertNotIn('evidence-local-operator', raw_text)
            self.assertNotIn('evidence-local-tool', raw_text)
            parsed = json.loads(json_path.read_text(encoding='utf-8'))
            self.assertTrue(parsed['all_passed'])

    def test_live_capture_does_not_mistake_gateway_success_for_real_cloud_or_devices(self):
        confirm_calls = 0

        def reply(_base_url, path, *_args, **_kwargs):
            nonlocal confirm_calls
            if path == '/api/v1/devices?include_states=1':
                return 200, {'mode': 'software-demo', 'workflow': 'local'}
            if path == '/api/v1/demo/preset':
                return 200, {}
            if path == '/api/v1/proposals':
                return 200, {'status': 'awaiting_confirmation', 'source': 'local-rules',
                             'proposal_id': 'proposal-1', 'digest': 'digest-1', 'trace': {}}
            if path == '/api/v1/confirm':
                confirm_calls += 1
                return 200, {'status': 'succeeded', 'duplicate': confirm_calls == 2}
            if path == '/api/v1/mcp/manifest':
                return 200, {'security_posture': {'actuator_execution_tools': 0}}
            raise AssertionError(path)

        with patch.object(capture_evidence, '_http_call', side_effect=reply):
            bundle = capture_evidence.capture_live('https://example.com', 'op-key')

        self.assertTrue(bundle['gateway_scenarios_passed'])
        self.assertFalse(bundle['agentarts_invoked'])
        self.assertFalse(bundle['physical_devices'])
        self.assertFalse(bundle['all_passed'])

    def test_live_capture_passes_when_agentarts_runtime_response_is_present(self):
        confirm_calls = 0

        def reply(_base_url, path, *_args, **_kwargs):
            nonlocal confirm_calls
            if path == '/api/v1/devices?include_states=1':
                return 200, {'mode': 'software-demo', 'workflow': 'agentarts'}
            if path == '/api/v1/demo/preset':
                return 200, {}
            if path == '/api/v1/proposals':
                return 200, {'status': 'awaiting_confirmation', 'source': 'agentarts',
                             'proposal_id': 'proposal-1', 'digest': 'digest-1',
                             'trace': {'agentarts_session_id': 'session-1',
                                       'agentarts_session_origin': 'sensehome_client',
                                       'agentarts_runtime': {'transport': 'https_response', 'http_status': 200,
                                                             'provider_trace_id': 'provider-trace-1'}}}
            if path == '/api/v1/confirm':
                confirm_calls += 1
                return 200, {'status': 'succeeded', 'duplicate': confirm_calls == 2}
            if path == '/api/v1/mcp/manifest':
                return 200, {'security_posture': {'actuator_execution_tools': 0}}
            raise AssertionError(path)

        with patch.object(capture_evidence, '_http_call', side_effect=reply):
            bundle = capture_evidence.capture_live('https://example.com', 'op-key')

        self.assertTrue(bundle['gateway_scenarios_passed'])
        self.assertTrue(bundle['agentarts_invoked'])
        self.assertFalse(bundle['home_assistant_connected'])
        self.assertFalse(bundle['physical_devices'])
        self.assertFalse(bundle['agentarts_console_trace_verified'])
        self.assertTrue(bundle['all_passed'])

    def test_live_capture_does_not_equate_local_session_id_with_runtime_evidence(self):
        def reply(_base_url, path, *_args, body=None, **_kwargs):
            if path == '/api/v1/devices?include_states=1':
                return 200, {'mode': 'software-demo', 'workflow': 'agentarts'}
            if path == '/api/v1/demo/preset':
                return 200, {}
            if path == '/api/v1/proposals':
                return 200, {'status': 'clarification', 'source': 'agentarts',
                             'trace': {'agentarts_session_id': 'locally-generated-id'},
                             'reason': 'op-key remote echo'}
            if path == '/api/v1/mcp/manifest':
                return 200, {}
            raise AssertionError(path)

        with patch.object(capture_evidence, '_http_call', side_effect=reply):
            bundle = capture_evidence.capture_live('https://example.com', 'op-key')
        self.assertFalse(bundle['agentarts_invoked'])
        self.assertNotIn('op-key', json.dumps(bundle))

    def test_live_capture_rejects_home_assistant_before_sending_a_request(self):
        with patch.object(capture_evidence, '_http_call',
                          return_value=(200, {'mode': 'home-assistant', 'workflow': 'agentarts'})) as http:
            with self.assertRaisesRegex(ValueError, 'software-demo'):
                capture_evidence.capture_live('https://example.com', 'op-key')
        self.assertEqual([call.args[1] for call in http.call_args_list], ['/api/v1/devices?include_states=1'])

    def test_live_capture_rejects_remote_http(self):
        with self.assertRaises(ValueError):
            capture_evidence.capture_live('http://example.com', 'op-key')


if __name__ == '__main__':
    unittest.main()

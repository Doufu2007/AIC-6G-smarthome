import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener


ASSETS_DIR = Path(__file__).resolve().parents[1]
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import capture_evidence
import capture_e02_readonly
import run_ablation
from agentarts import AgentArtsWorkflow


class AblationAndEvidenceTests(unittest.TestCase):
    def test_e02_keeps_the_cloud_response_separate_from_edge_readback(self):
        workflow = AgentArtsWorkflow('https://example.com/e02', 'fixture-runtime-key')
        targets = sorted(capture_e02_readonly.OBSERVATIONS)
        for observations in (targets, targets[:1]):
            with self.subTest(observations=observations), tempfile.TemporaryDirectory() as work:
                body = {'proposal': {'result_kind': 'read_only_report', 'intent_type': 'device_inspection',
                                     'actions': [], 'checklist': {'observations': observations}}}
                reply = (200, {'X-Request-Id': 'fixture-trace'}, 'OK', json.dumps(body).encode())
                with patch('agentarts.request_response', return_value=reply) as request:
                    report = capture_e02_readonly.capture(work, workflow=workflow)
                request.assert_called_once()
                self.assertEqual(report['agentarts_session_id'], report['edge_agentarts_session_id'])
                self.assertEqual(report['agentarts_transport']['provider_trace_id'], 'fixture-trace')
                self.assertEqual(report['structured_cloud_return']['observations'],
                                 [{'entity_id': entity} for entity in observations])
                self.assertEqual([row['entity_id'] for row in report['edge_result']['observations']], targets)
                self.assertEqual(report['edge_device_dispatches'], 0)
                self.assertEqual(report['cloud_contract_passed'], observations == targets)
                self.assertFalse(report['edge_mcp_matches_readback'])
                self.assertFalse(report['console_trace_verified'])
                self.assertNotIn('fixture-runtime-key', json.dumps(report))

    def test_e02_records_successful_authenticated_mcp_state_reads(self):
        workflow = AgentArtsWorkflow('https://example.com/e02', 'fixture-runtime-key')
        targets = sorted(capture_e02_readonly.OBSERVATIONS)
        server_type = capture_e02_readonly.ThreadingHTTPServer
        servers = []

        def open_server(*args):
            server = server_type(*args)
            servers.append(server)
            return server

        def call_fixture(_request, _timeout):
            body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                    'params': {'name': capture_e02_readonly.STATE_TOOL,
                               'arguments': {'entity_ids': targets}}}
            callback = Request(f'http://127.0.0.1:{servers[0].server_port}/mcp',
                               data=json.dumps(body).encode(),
                               headers={'Authorization': 'Bearer fixture-tool-key',
                                        'Content-Type': 'application/json'})
            with build_opener(ProxyHandler({})).open(callback, timeout=5) as response:
                self.assertFalse(json.load(response)['result']['isError'])
            reply = {'proposal': {'result_kind': 'read_only_report', 'intent_type': 'device_inspection',
                                  'actions': [], 'checklist': {'observations': targets}}}
            return 200, {}, 'OK', json.dumps(reply).encode()

        with (tempfile.TemporaryDirectory() as work,
              patch.object(capture_e02_readonly, 'ThreadingHTTPServer', side_effect=open_server),
              patch('agentarts.request_response', side_effect=call_fixture)):
            report = capture_e02_readonly.capture(work, workflow=workflow, tool_key='fixture-tool-key')
        self.assertTrue(report['cloud_contract_passed'])
        self.assertTrue(report['edge_mcp_matches_readback'])
        self.assertEqual(len(report['edge_mcp_state_reads']), 1)
        self.assertEqual(report['edge_mcp_state_reads'][0]['observations'], report['edge_result']['observations'])
        self.assertFalse(report['console_trace_verified'])
        self.assertNotIn('fixture-tool-key', json.dumps(report))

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

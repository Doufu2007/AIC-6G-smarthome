import json
import unittest
from unittest.mock import patch

from agentarts import AgentArtsWorkflow


class AgentArtsContractTests(unittest.TestCase):
    def test_gateway_and_household_requests_use_separate_context_contracts(self):
        from agentarts import build_household_context

        devices = [
            {'entity_id': 'light.private_serial_number', 'room': '书房', 'name': '阅读灯',
             'kind': 'light', 'access': 'control', 'available': True,
             'supported_services': ['light.turn_on', 'light.turn_off'], 'state': 'on',
             'source': 'home-assistant', 'brightness': 20, 'address': 'private-address'},
        ]
        context, refs = build_household_context(devices)
        other_context, _ = build_household_context(devices)
        candidate = context['candidates'][0]
        self.assertEqual(context['schema_version'], 1)
        self.assertEqual(candidate['room'], '书房')
        self.assertEqual(candidate['name'], '阅读灯')
        self.assertEqual(candidate['capabilities'], ['light.turn_on', 'light.turn_off'])
        self.assertEqual(refs, {candidate['ref']: 'light.private_serial_number'})
        self.assertNotEqual(candidate['ref'], other_context['candidates'][0]['ref'])
        self.assertEqual(set(candidate), {'ref', 'room', 'name', 'kind', 'capabilities'})
        gateway = AgentArtsWorkflow('https://example.test/run', 'runtime-key')
        home = AgentArtsWorkflow('https://example.test/run', 'runtime-key', mode='household')

        data = b'{"proposal":{"result_kind":"clarification","actions":[]}}'
        with patch('agentarts.request_response', return_value=(200, {}, 'OK', data)) as request:
            gateway('demo', 'legacy-context')
            self.assertEqual(json.loads(request.call_args.args[0].data),
                             {'inputs': {'query': 'demo', 'context': 'legacy-context'}})
            home('home', '', home_context=context)
            wire = json.loads(request.call_args.args[0].data)['inputs']
            self.assertEqual(wire['query'], 'home')
            self.assertEqual(wire['context'], '')
            self.assertEqual(json.loads(wire['home_context']), context)
            self.assertNotIn('private_serial_number', json.dumps(wire))
            with self.assertRaisesRegex(ValueError, 'household context'):
                home('home', 'legacy-context')
            self.assertEqual(request.call_count, 2)

    def test_transport_attestation_ignores_model_trace_and_labels_client_session(self):
        payload = b'{"proposal":{"result_kind":"clarification","trace_id":"from-model"}}'
        headers = {'x-request-id': 'provider-id-42'}
        workflow = AgentArtsWorkflow('https://example.test/run', 'runtime-key')
        with patch('agentarts.request_response', return_value=(200, headers, 'OK', payload)) as request:
            response = workflow('preview', 'legacy')
        self.assertEqual(response['trace_id'], 'from-model')
        trace = workflow.last_trace
        self.assertEqual(trace['transport'], 'https_response')
        self.assertEqual(trace['http_status'], 200)
        self.assertEqual(trace['provider_trace_id'], 'provider-id-42')
        self.assertEqual(trace['provider_trace_header'], 'x-request-id')
        self.assertEqual(trace['session_id'], request.call_args.args[0].get_header('X-hw-agentarts-session-id'))

    def test_failed_response_cannot_be_reported_as_a_successful_cloud_result(self):
        payload = b'{"proposal":{"result_kind":"clarification","actions":[]}}'
        workflow = AgentArtsWorkflow('https://example.test/run', 'runtime-key')
        with patch('agentarts.request_response', return_value=(302, {}, 'Redirect', payload)):
            with self.assertRaisesRegex(Exception, '302'):
                workflow('preview', 'legacy')
        self.assertEqual(workflow.last_trace['status'], 'error')
        self.assertEqual(workflow.last_trace['http_status'], 302)

    def test_versioned_intent_wrapper_can_be_returned_directly(self):
        raw = b'{"intent":{"schema_version":1,"kind":"clarify"}}'
        workflow = AgentArtsWorkflow('https://example.test/run', 'runtime-key')
        with patch('agentarts.request_response', return_value=(200, {}, 'OK', raw)):
            self.assertEqual(workflow('demo', '')['intent']['schema_version'], 1)
        self.assertEqual(workflow.last_trace['resolved_path'], '')

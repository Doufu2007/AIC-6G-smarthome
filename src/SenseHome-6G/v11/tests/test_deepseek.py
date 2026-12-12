import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

from deepseek import DeepSeekError, DeepSeekPlanner, LocalModelPlanner
from web_demo import DemoApp, DemoHandler


def content_response(content, *, finish_reason='stop'):
    body = {'choices': [{'finish_reason': finish_reason, 'message': {'content': content}}]}
    return 200, {'x-request-id': 'ds-test-01'}, 'OK', json.dumps(body).encode('utf-8')


def intent_response(*steps, kind='control'):
    return content_response(json.dumps(dict(schema_version=1, kind=kind, steps=steps)))


class LocalModelTests(unittest.TestCase):
    def test_loopback_model_writes_only_after_operator_confirmation(self):
        response = intent_response({'select': {'name': '阅读灯'}, 'operation': 'on'})
        with TemporaryDirectory() as folder, patch.dict(os.environ, {'SENSEHOME_LOCAL_MODEL_KEY': 'local-test'}):
            app = DemoApp(folder, 'operator-key', 'tool-key', local_model=LocalModelPlanner(18180))
            with patch('deepseek.request_response', return_value=response) as transport:
                card = app.operator_proposal('让我希望不做无关处理', 'test-session')
                self.assertEqual(card['status'], 'clarification')
                card = app._model_proposal('让阅读灯亮起来', 'test-session')
                self.assertEqual(card['status'], 'awaiting_confirmation')
                self.assertEqual(card['planning_origin'], 'local_model_intent')
                self.assertEqual(card['local_model_runtime']['transport'], 'loopback_http_response')
                self.assertEqual(app.controller.client.calls, 0)
                request = transport.call_args.args[0]
                self.assertEqual(request.full_url, 'http://127.0.0.1:18180/v1/chat/completions')
                self.assertEqual(request.get_header('Authorization'), 'Bearer local-test')
                self.assertNotIn('thinking', json.loads(request.data))
            confirm = dict(proposal_id=card['proposal_id'], digest=card['digest'],
                           request_id='local-test-confirm', confirmed=True)
            self.assertEqual(app.confirm(confirm, owner='test-session')['status'], 'succeeded')
            self.assertTrue(app.confirm(confirm, owner='test-session')['duplicate'])
            self.assertEqual(app.controller.client.calls, 1)


class DeepSeekTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.planner = DeepSeekPlanner('test-key')
        self.app = DemoApp(Path(directory.name), 'operator-key', 'tool-key', deepseek=self.planner)

    def propose(self, text, *, local_only=False):
        return self.app.operator_proposal(text, 'test-session', local_only=local_only)

    def test_colloquial_no_upload_executes_only_through_local_proposal(self):
        with patch('deepseek.request_response') as transport:
            card = self.propose('别把指令传到云端，在本地打开厨房灯')
        transport.assert_not_called()
        self.assertEqual(card['status'], 'awaiting_confirmation')
        self.assertEqual(card['actions'][0]['entity_id'], 'light.kitchen')
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_provider_request_and_runtime_exclude_local_context_and_keys(self):
        response = intent_response({'select': {'name': '卧室灯'}, 'operation': 'on'})
        with patch('deepseek.request_response', return_value=response) as transport:
            card = self.propose('打开卧室灯')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        self.assertEqual(card['planning_origin'], 'deepseek_intent')
        self.assertTrue(card['deepseek_attempted'])
        self.assertEqual(card['deepseek_runtime']['provider_request_id'], 'ds-test-01')
        self.assertEqual(card['actions'], [dict(entity_id='light.bedroom', service='light.turn_on', data={})])
        self.assertEqual(self.app.controller.client.calls, 0)
        request = transport.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.deepseek.com/chat/completions')
        body = json.loads(request.data)
        self.assertEqual(body['model'], 'deepseek-flash')
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['messages'][-1], {'role': 'user', 'content': '打开卧室灯'})
        for value in (b'light.bedroom', b'light.reading', b'test-key', b'operator-key'):
            self.assertNotIn(value, request.data)
        self.assertNotIn('test-key', json.dumps(card))
        self.assertEqual(self.app.controller.confirm(dict(
            proposal_id=card['proposal_id'], digest=card['digest'],
            request_id='deepseek-confirm', confirmed=True))['status'], 'succeeded')
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_grounded_effect_can_use_model_candidate(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 40})
        response = intent_response({'select': {'name': '阅读灯'}, 'operation': 'set',
                                    'value': {'magnitude': 48, 'unit': 'percent'}})
        with patch('deepseek.request_response', return_value=response):
            card = self.propose('让阅读灯更亮一点')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        self.assertEqual(card['actions'][0]['data']['brightness_pct'], 48)
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_relative_effect_checks_direction_before_a_card_exists(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 40})
        for operation, value in (
            ('off', {}),
            ('set', {'value': dict(magnitude=20, unit='percent')}),
        ):
            with self.subTest(operation=operation):
                response = intent_response({'select': {'name': '阅读灯'}, 'operation': operation, **value})
                with patch('deepseek.request_response', return_value=response):
                    card = self.propose('让阅读灯更亮一点')
                self.assertEqual(card['status'], 'clarification')
                self.assertEqual(card['actions'], [])

    def test_provider_cannot_change_explicit_scope_direction_or_parameters(self):
        for text, selector, operation, value in (
            ('打开卧室灯', {'name': '厨房灯'}, 'on', {}),
            ('打开卧室灯', {'name': '卧室灯'}, 'off', {}),
            ('把阅读灯调到40%', {'name': '阅读灯'}, 'set', {'value': dict(unit='percent', magnitude=90)}),
            ('别关卧室灯', {'name': '卧室灯'}, 'off', {}),
        ):
            with self.subTest(text=text, operation=operation):
                response = intent_response({'select': selector, 'operation': operation, **value})
                with patch('deepseek.request_response', return_value=response):
                    card = self.propose(text)
                self.assertEqual(card['status'], 'clarification')
                self.assertEqual(card['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_provider_query_scope_is_checked_against_original_request(self):
        query = {'select': {'name': '客厅温度'}, 'operation': 'read'}
        response = intent_response(query, kind='query')
        with patch('deepseek.request_response', return_value=response):
            card = self.propose('客厅现在几度呀？')
            unrelated = self.propose('打开卧室灯')
        self.assertEqual(card['status'], 'read_only_report')
        self.assertEqual(card['checklist']['observations'][0]['entity_id'], 'sensor.living_temperature')
        self.assertEqual(card['actions'], [])
        self.assertEqual(unrelated['status'], 'clarification')

    def test_finalized_local_routes_do_not_transmit(self):
        with patch('deepseek.request_response') as transport:
            self.propose('仅在本地，打开卧室灯')
            self.propose('请离线运行，打开卧室灯')
            self.propose('打开卧室灯', local_only=True)
            self.propose('二十分钟后帮我把卧室灯关了')
        transport.assert_not_called()

    def test_unavailable_or_invalid_response_exposes_local_retry(self):
        responses = (
            (401, {}, 'error', b'sensitive echoed credential test-key'),
            content_response('{"incomplete":'),
            content_response('   '),
            content_response('{"schema_version":1,"kind":"clarify"}', finish_reason='length'),
            content_response('{"kind":"control","actions":[]}'),
        )
        for response in responses:
            with self.subTest(response=response[0]):
                with patch('deepseek.request_response', return_value=response):
                    card = self.propose('打开卧室灯')
                self.assertTrue(card['deepseek_attempted'])
                self.assertTrue(card['local_retry_available'])
                self.assertEqual(card['actions'], [])
                self.assertNotIn('test-key', json.dumps(card))
        self.assertEqual(self.propose('打开卧室灯', local_only=True)['status'], 'awaiting_confirmation')

    def test_model_clarification_can_use_a_verified_local_plan(self):
        response = content_response('{"schema_version":1,"kind":"clarify"}')
        with patch('deepseek.request_response', return_value=response):
            card = self.propose('打开卧室灯')
        self.assertTrue(card['deepseek_attempted'])
        self.assertEqual(card['planning_origin'], 'local_after_model_clarification')
        self.assertEqual(card['actions'], [dict(entity_id='light.bedroom', service='light.turn_on', data={})])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_invalid_environment_and_transport_errors_are_sanitized(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'DEEPSEEK_API_KEY'):
                DeepSeekPlanner.from_env()
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'test-key', 'DEEPSEEK_TIMEOUT': 'NaN'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'DEEPSEEK_TIMEOUT'):
                DeepSeekPlanner.from_env()
        with patch('deepseek.request_response', side_effect=OSError('sensitive test-key')):
            with self.assertRaises(DeepSeekError) as failure:
                self.planner('打开卧室灯')
        self.assertNotIn('test-key', str(failure.exception))

    def test_environment_defaults_and_model_override(self):
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'test-key'}, clear=True):
            self.assertEqual(DeepSeekPlanner.from_env().model, 'deepseek-flash')
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'test-key',
                                    'DEEPSEEK_MODEL': 'deepseek-v4-pro',
                                    'DEEPSEEK_TIMEOUT': '15'}, clear=True):
            planner = DeepSeekPlanner.from_env()
        with patch('deepseek.request_response', return_value=content_response(
                '{"schema_version":1,"kind":"clarify"}')) as transport:
            _, runtime = planner('帮我安排一下')
        request, timeout = transport.call_args.args
        self.assertEqual(json.loads(request.data)['model'], 'deepseek-v4-pro')
        self.assertEqual(runtime['model'], 'deepseek-v4-pro')
        self.assertEqual(timeout, 15)

    def test_web_route_owns_proposal_confirmation_and_replay(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), DemoHandler) as server:
            server.app = self.app
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{server.server_port}/api/v1'
            headers = {'Authorization': 'Bearer operator-key', 'X-SenseHome-Session': 'test-deepseek-session',
                       'Content-Type': 'application/json'}
            opener = build_opener(ProxyHandler({}))

            def call(path, body=None):
                data = json.dumps(body).encode() if body is not None else None
                with opener.open(Request(url + path, data=data, headers=headers), timeout=3) as response:
                    return json.load(response)

            try:
                self.assertEqual(call('/devices')['workflow'], 'deepseek')
                choice = intent_response({'select': {'name': '卧室灯'}, 'operation': 'on'})
                with patch('deepseek.request_response', return_value=choice):
                    card = call('/proposals', {'text': '打开卧室灯'})
                self.assertEqual(card['trace']['agent_role'], 'deepseek')
                self.assertEqual(card['status'], 'awaiting_confirmation')
                self.assertEqual(self.app.controller.client.calls, 0)
                confirmation = {key: card[key] for key in ('proposal_id', 'digest')}
                confirmation.update(request_id='http-deepseek-confirm', confirmed=True)
                self.assertEqual(call('/confirm', confirmation)['status'], 'succeeded')
                self.assertTrue(call('/confirm', confirmation)['duplicate'])
                self.assertEqual(self.app.controller.client.calls, 1)
            finally:
                server.shutdown()
                thread.join(timeout=3)


if __name__ == '__main__':
    unittest.main()

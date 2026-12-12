import tempfile
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agentarts import AgentArtsWorkflow

from web_demo import DemoApp


class WebDemoTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = DemoApp(self.directory.name, 'operator-secret', 'tool-secret')

    def test_software_demo_has_no_home_assistant_care_monitor(self):
        self.assertIsNone(self.app.care_monitor)

    def test_preauthorized_lamp_command_returns_a_readback_and_replays_once(self):
        config = Path(self.directory.name) / 'auto_lights.json'
        config.write_text('{"light.reading":["on","off","brightness"]}', encoding='utf-8')
        app = DemoApp(self.directory.name, 'operator-secret', 'tool-secret')
        path = '/api/v1/proposals'
        request = {'text': '把阅读灯调到40%', 'request_id': 'household-test-01'}
        reply = app.dispatch('POST', path, {}, request, 'operator', 'alice')
        self.assertEqual(reply['status'], 'succeeded')
        self.assertEqual(reply['steps'][0]['status'], 'verified')
        restarted = DemoApp(self.directory.name, 'operator-secret', 'tool-secret')
        replay = restarted.dispatch('POST', path, {}, request, 'operator', 'alice')
        self.assertTrue(replay['duplicate'])
        self.assertEqual(restarted.controller.client.calls, 0)
        with self.assertRaises(ValueError):
            restarted.dispatch('POST', path, {}, {**request, 'text': '关闭阅读灯'}, 'operator', 'alice')
        ordinary = restarted.dispatch('POST', path, {}, {'text': '打开厨房灯',
                                      'request_id': 'household-test-02'}, 'operator', 'alice')
        self.assertEqual(ordinary['status'], 'awaiting_confirmation')
        self.assertEqual(restarted.controller.client.calls, 0)

    def test_agent_tool_cannot_confirm_and_duplicate_is_replayed(self):
        card = self.app.propose({'text': '打开书房阅读灯'}, owner='alice')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        body = {key: card[key] for key in ('proposal_id', 'digest')}
        body.update(request_id='test-one', confirmed=True)
        with self.assertRaises(PermissionError):
            self.app.confirm(body, owner='tool')
        self.assertEqual(self.app.controller.snapshot(['light.reading'])['light.reading']['state'], 'off')
        self.assertEqual(self.app.confirm(body, owner='alice')['status'], 'succeeded')
        self.assertTrue(self.app.confirm(body, owner='alice')['duplicate'])
        self.assertEqual(self.app.controller.snapshot(['light.reading'])['light.reading']['state'], 'on')

    def test_candidate_cannot_strip_negation(self):
        candidate = {'result_kind': 'proposal', 'reason': 'light', 'actions': [
            {'entity_id': 'light.reading', 'service': 'light.turn_on', 'data': {}}]}
        result = self.app.propose({'text': '不要打开阅读灯', 'candidate': candidate}, owner='alice')
        self.assertEqual(result['status'], 'clarification')

    def test_workflow_context_binds_original_text_and_owner(self):
        with self.app.workflow_context('alice', '打开书房阅读灯') as context:
            with self.assertRaises(PermissionError):
                self.app.tool_proposal({'context': context, 'text': '打开客厅顶灯'})
            card = self.app.tool_proposal({'context': context, 'text': '打开书房阅读灯'})
            self.assertEqual(card['status'], 'awaiting_confirmation')
            self.assertEqual(self.app.owned_proposal(card['proposal_id'], 'alice'), card)
        with self.assertRaises(PermissionError):
            self.app.tool_proposal({'context': context, 'text': '打开书房阅读灯'})

    def test_workflow_can_only_return_card_created_for_this_invocation(self):
        self.app.workflow = lambda text, context: self.app.tool_proposal({'context': context, 'text': text})
        card = self.app.operator_proposal('打开书房阅读灯', 'alice')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        self.assertEqual(card['source'], 'agentarts')
        self.assertEqual(card['planning_origin'], 'gateway_local_tool')
        self.app.workflow = lambda text, context: card
        self.assertEqual(self.app.operator_proposal('打开客厅顶灯', 'alice')['code'], 'model_unavailable')

    def test_agentarts_transport_does_not_claim_locally_resolved_plan(self):
        self.app.workflow = Mock(return_value={'status': 'clarification'})
        self.app.workflow.last_trace = {'status': 'ok', 'http_status': 200, 'transport': 'https_response'}
        card = self.app.operator_proposal('阳台上还有灯亮着吗', 'alice')
        self.app.workflow.assert_called_once()
        self.assertEqual(card['status'], 'read_only_report')
        self.assertEqual(card['planning_origin'], 'local_intent')
        self.assertEqual(card['trace']['agentarts_runtime']['http_status'], 200)
        clarification = self.app.operator_proposal('能帮我安排一下吗', 'alice')
        self.assertEqual(clarification['planning_origin'], 'agentarts_gateway')
        self.assertEqual(clarification['trace']['agentarts_runtime']['http_status'], 200)

    def test_workflow_runtime_payload_and_response(self):
        import json

        adapter = AgentArtsWorkflow('https://example.com/run', 'runtime-key', result_path='outputs.proposal')
        raw = b'{"outputs":{"proposal":"{\\"status\\":\\"clarification\\"}"}}'
        with patch('agentarts.request_response', return_value=(200, {}, 'OK', raw)) as request:
            self.assertEqual(adapter('打开灯', 'one-context'), {'status': 'clarification'})
        outgoing, timeout = request.call_args.args
        self.assertEqual(timeout, 20)
        self.assertEqual(outgoing.get_header('Authorization'), 'Bearer runtime-key')
        self.assertTrue(outgoing.get_header('X-hw-agentarts-session-id'))
        self.assertEqual(json.loads(outgoing.data), {'inputs': {'query': '打开灯', 'context': 'one-context'}})

    def test_home_assistant_care_sources_create_real_source_incidents(self):
        class FixtureHA:
            def __init__(self, *args, **kwargs):
                self.states = {
                    'light.test': dict(entity_id='light.test', state='off', attributes={},
                                       last_updated='2026-11-26T10:00:00+00:00'),
                    'binary_sensor.bedroom_sos': dict(entity_id='binary_sensor.bedroom_sos', state='on',
                                                      attributes={}, last_updated='2026-11-26T10:01:00+00:00',
                                                      last_changed='2026-11-26T10:01:00+00:00'),
                }

            def get_state(self, entity_id):
                return self.states[entity_id]

            def get_states(self):
                return list(self.states.values())

        folder = Path(self.directory.name) / 'ha-home'
        folder.mkdir()
        (folder / 'catalog.json').write_text(json.dumps([
            dict(entity_id='light.test', kind='light', room='卧室', name='床头灯', aliases=[], available=True)
        ]), encoding='utf8')
        (folder / 'care_sources.json').write_text(json.dumps({
            'binary_sensor.bedroom_sos': {'area_id': 'bedroom'}
        }), encoding='utf8')
        with patch('web_demo.HAClient', FixtureHA):
            app = DemoApp(folder, 'operator-secret', 'tool-secret', ha_url='http://127.0.0.1:8123', ha_token='token')
        care_monitor = getattr(app, 'care_monitor', None)
        self.assertIsNotNone(care_monitor, 'Home Assistant SOS sources are not wired into the web service')
        incidents = care_monitor.poll_once()
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]['source'], 'home_assistant')
        self.assertEqual(incidents[0]['source_entity_id'], 'binary_sensor.bedroom_sos')
        response = app.dispatch('GET', '/api/v1/care/incidents', {}, {}, 'operator', 'operator-session')
        self.assertEqual(response['care_monitor'][0]['status'], 'ok')

    def test_background_schedule_does_not_wait_for_home_assistant_poll(self):
        stop = threading.Event()
        poll_started = threading.Event()
        release_poll = threading.Event()
        scheduler_ran = threading.Event()

        def slow_poll(**kwargs):
            poll_started.set()
            release_poll.wait(5)

        self.app.care_monitor = Mock(poll_once=slow_poll)
        self.app.scheduler.run_due = scheduler_ran.set
        care_worker = threading.Thread(target=self.app.background_care, args=(stop,))
        schedule_worker = threading.Thread(target=self.app.background, args=(stop,))
        care_worker.start()
        try:
            self.assertTrue(poll_started.wait(2))
            schedule_worker.start()
            self.assertTrue(scheduler_ran.wait(2))
        finally:
            stop.set()
            release_poll.set()
            care_worker.join()
            if schedule_worker.ident is not None:
                schedule_worker.join()


if __name__ == '__main__':
    unittest.main()

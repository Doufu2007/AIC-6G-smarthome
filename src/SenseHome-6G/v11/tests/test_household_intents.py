from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from web_demo import DemoApp


class HouseholdIntentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = DemoApp(Path(directory.name), 'operator-key', 'tool-key')

    def propose(self, text):
        return self.app.operator_proposal(text, 'test-session')

    def test_reading_relative_brightness_requests_a_proposal(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 40})
        result = self.propose('书房太暗啦，给我亮一点')
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['actions'][0]['entity_id'], 'light.reading')
        self.assertEqual(result['actions'][0]['service'], 'light.turn_on')
        self.assertEqual(result['actions'][0]['data'], {'brightness_pct': 50})
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_queries_on_lights_without_generating_actions(self):
        result = self.propose('阳台上还有灯亮着吗？')
        self.assertEqual(result['status'], 'read_only_report')
        self.assertEqual(result['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_immediate_condition_is_read_before_proposing(self):
        text = '如果卧室灯正亮着，关掉它。'
        inactive = self.propose(text)
        self.assertEqual(inactive['status'], 'read_only_report')
        self.app.controller.client.call_service('light.bedroom', 'light.turn_on', {})
        active = self.propose(text)
        self.assertEqual(active['status'], 'awaiting_confirmation')
        self.assertEqual(active['actions'], [
            {'entity_id': 'light.bedroom', 'service': 'light.turn_off', 'data': {}},
        ])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_exclusion_and_state_filter_are_preserved(self):
        self.app.controller.client.call_service('light.patio', 'light.turn_on', {})
        result = self.propose('先别碰客厅，把阳台和卧室已经亮着的灯都关掉。')
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual([a['entity_id'] for a in result['actions']], ['light.patio'])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_relative_time_uses_configured_scheduler(self):
        result = self.propose('二十分钟后帮我把卧室灯关了')
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['delay_seconds'], 1200)
        self.assertEqual(result['actions'][0]['entity_id'], 'light.bedroom')
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_room_alias_uses_same_device_as_primary_room(self):
        original = self.propose('打开卫生间的灯')
        alias = self.propose('打开厕所的灯')
        self.assertEqual(alias['status'], 'awaiting_confirmation')
        self.assertEqual(alias['actions'], original['actions'])

    def test_state_rule_uses_live_transition_and_can_be_cancelled(self):
        scheduled = self.propose('当入户门磁打开时，就打开门口灯')
        self.assertEqual(scheduled['status'], 'awaiting_confirmation')
        key = scheduled['schedule_id']
        scheduler = self.app.scheduler
        self.assertEqual(scheduler.confirm(key, scheduled['digest'])['status'], 'armed')
        reader = self.app.inventory.get_device_state
        scheduler.observe_rules(reader)
        self.assertEqual(scheduler.run_due(read_state=reader), [])
        self.app.inventory.set_extra_state('binary_sensor.front_door', 'on', 'event-1')
        scheduler.observe_rules(reader)
        self.assertEqual(scheduler.run_due(read_state=reader)[0]['receipt']['status'], 'succeeded')
        scheduler.observe_rules(reader)
        self.assertEqual(scheduler.run_due(read_state=reader), [])
        self.assertEqual(self.app.controller.client.calls, 1)
        self.assertEqual(scheduler.cancel(key)['status'], 'cancelled')

    def test_changed_observation_after_trigger_stops_dispatch(self):
        draft = self.propose('当入户门磁打开时，就打开门口灯')
        scheduler = self.app.scheduler
        scheduler.confirm(draft['schedule_id'], draft['digest'])
        reader = self.app.inventory.get_device_state
        scheduler.observe_rules(reader)
        self.app.inventory.set_extra_state('binary_sensor.front_door', 'on', 'event-1')
        scheduler.observe_rules(reader)
        self.app.inventory.set_extra_state('binary_sensor.front_door', 'off', 'event-2')
        self.app.inventory.set_extra_state('binary_sensor.front_door', 'on', 'event-3')
        result, = scheduler.run_due(read_state=reader)
        self.assertEqual(result['receipt']['status'], 'rejected')
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_intent_read_only_query_independently_blocks_cloud_writes(self):
        def cloud(*_):
            return {'schema_version': 1, 'kind': 'control', 'steps': [
                {'select': {'area': '客厅', 'capability': 'light'}, 'operation': 'off'},
            ]}
        self.app.workflow = cloud
        result = self.propose('阳台上还有灯亮着吗？')
        self.assertEqual(result['status'], 'read_only_report')
        self.assertEqual(result['actions'], [])

    def test_cloud_failure_has_explicit_local_retry(self):
        def fail(*_):
            raise OSError('transport failed')
        self.app.workflow = fail
        result = self.propose('打开厨房的灯')
        self.assertTrue(result['local_retry_available'])
        local = self.app.operator_proposal('打开厨房的灯', 'test-session', local_only=True)
        self.assertEqual(local['status'], 'awaiting_confirmation')

    def test_household_cloud_context_is_scoped_and_the_original_action_is_checked(self):
        class Workflow:
            mode = 'household'

            def __call__(self, text, context, *, home_context):
                self.context = home_context
                ref = next(device['ref'] for device in home_context['candidates'] if device['kind'] == 'light')
                return {'schema_version': 1, 'kind': 'control', 'steps': [
                    {'select': {'ref': ref}, 'operation': 'off'},
                ]}
        workflow = Workflow()
        self.app.workflow = workflow
        result = self.propose('打开厨房的灯')
        self.assertEqual(result['status'], 'clarification')
        self.assertEqual(result['actions'], [])
        self.assertEqual([device['room'] for device in workflow.context['candidates']], ['厨房'])
        self.assertNotIn('entity_id', workflow.context['candidates'][0])

    def test_structured_legacy_result_cannot_switch_a_different_room(self):
        self.app.workflow = lambda *_: {
            'result_kind': 'proposal', 'intent_type': 'device_control',
            'actions': [{'entity_id': 'light.living', 'service': 'light.turn_off', 'data': {}}],
            'reason': 'test candidate',
        }
        result = self.propose('关掉书房阅读灯')
        self.assertEqual(result['status'], 'clarification')
        self.assertEqual(result['actions'], [])

    def test_wrong_cloud_observation_does_not_override_explicit_query(self):
        self.app.workflow = lambda *_: {
            'schema_version': 1, 'kind': 'query',
            'steps': [{'select': {'area': '卧室', 'capability': 'light'}, 'operation': 'read'}],
        }
        for text, expected in (
            ('查看客厅温度', ['sensor.living_temperature']),
            ('告诉我客厅温度', ['sensor.living_temperature']),
            ('查看门磁和客厅温度', ['binary_sensor.front_door', 'sensor.living_temperature']),
        ):
            with self.subTest(text=text):
                result = self.propose(text)
                self.assertEqual(result['status'], 'read_only_report')
                self.assertEqual([item['entity_id'] for item in result['checklist']['observations']], expected)

    def test_whole_home_batches_must_be_opened_and_confirmed_separately(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [
                dict(entity_id=f'light.custom_{index}', room='试验房', name=f'灯{index}',
                     kind='light', aliases=[], available=True)
                for index in range(10)
            ]
            (root / 'catalog.json').write_text(json.dumps(rows), encoding='utf-8')
            states = {row['entity_id']: dict(state='on', attributes={}, last_updated='initial') for row in rows}
            (root / 'software_states.json').write_text(json.dumps(states), encoding='utf-8')
            app = DemoApp(root, 'operator', 'tool')
            plan = app.dispatch('POST', '/api/v1/proposals', {}, {'text': '全屋的灯一起关闭'}, 'operator', 'owner')
            self.assertEqual(plan['status'], 'batch_review')
            self.assertEqual(app.controller.client.calls, 0)
            path = '/api/v1/batches/' + plan['batch_id']
            with self.assertRaises(KeyError):
                app.dispatch('POST', path + '/0', {}, {}, 'operator', 'other')
            with self.assertRaises(ValueError):
                app.dispatch('POST', path + '/1', {}, {}, 'operator', 'owner')
            first = app.dispatch('POST', path + '/0', {}, {}, 'operator', 'owner')
            self.assertEqual(len(first['actions']), 8)
            request = dict(proposal_id=first['proposal_id'], digest=first['digest'],
                           request_id='batch-test-request', confirmed=True)
            with self.assertRaises(PermissionError):
                app.dispatch('POST', '/api/v1/confirm', {}, request, 'operator', 'owner')
            receipt = app.dispatch('POST', path + '/0/confirm', {}, request, 'operator', 'owner')
            self.assertEqual(receipt['status'], 'succeeded')
            self.assertEqual(receipt['next_batch_index'], 1)
            replay = app.dispatch('POST', path + '/0/confirm', {}, request, 'operator', 'owner')
            self.assertTrue(replay['duplicate'])
            self.assertEqual(app.controller.client.calls, 8)
            second = app.dispatch('POST', path + '/1', {}, {}, 'operator', 'owner')
            self.assertEqual(second['status'], 'awaiting_confirmation')
            self.assertGreater(len(second['actions']), 0)
            app.controller.client.call_service(second['actions'][0]['entity_id'], 'light.turn_on', {'brightness_pct': 45})
            changed = dict(proposal_id=second['proposal_id'], digest=second['digest'],
                           request_id='batch-test-second', confirmed=True)
            with self.assertRaisesRegex(ValueError, 'state changed'):
                app.dispatch('POST', path + '/1/confirm', {}, changed, 'operator', 'owner')
            self.assertEqual(app.controller.client.calls, 9)

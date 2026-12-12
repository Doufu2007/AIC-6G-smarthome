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

    def test_model_cannot_crash_when_it_tries_to_control_a_read_only_camera(self):
        self.app.intent_model_source = 'deepseek'
        self.app.intent_model = lambda _text: ({
            'schema_version': 1,
            'kind': 'control',
            'steps': [{'select': {'area': '门口', 'capability': 'camera'}, 'operation': 'on'}],
        }, {'elapsed_ms': 1})

        result = self.propose('打开门口的监控')

        self.assertTrue(result['deepseek_attempted'])
        self.assertEqual(result['status'], 'clarification')
        self.assertEqual(result['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_relative_light_command_preserves_the_excluded_room(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 40})
        result = self.propose('书房灯亮一点，客厅别动')
        self.assertEqual(result['actions'], [
            dict(entity_id='light.reading', service='light.turn_on', data={'brightness_pct': 50}),
        ])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_pronoun_with_two_targets_asks_and_accepts_a_room_reply(self):
        self.propose('打开厨房灯，再打开卧室灯')
        self.assertEqual(self.propose('把它关了')['status'], 'clarification')
        self.assertEqual(self.propose('卧室那盏')['actions'], [
            dict(entity_id='light.bedroom', service='light.turn_off', data={}),
        ])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_pronoun_follow_up_reuses_one_recent_target(self):
        self.assertEqual(self.propose('打开客厅灯')['status'], 'awaiting_confirmation')

        result = self.propose('把它关了')

        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['actions'], [
            dict(entity_id='light.living', service='light.turn_off', data={}),
        ])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_relative_pronoun_follow_up_uses_the_recent_light_state(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 40})
        self.assertEqual(self.propose('打开阅读灯')['status'], 'awaiting_confirmation')

        result = self.propose('再亮一点')

        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['actions'], [
            dict(entity_id='light.reading', service='light.turn_on', data={'brightness_pct': 50}),
        ])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_relative_pronoun_follow_up_adjusts_the_previous_brightness_proposal(self):
        self.assertEqual(self.propose('把阅读灯调到30%')['actions'][0]['data'], {'brightness_pct': 30})

        result = self.propose('再调低一点')

        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['actions'], [
            dict(entity_id='light.reading', service='light.turn_on', data={'brightness_pct': 20}),
        ])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_temperature_follow_up_adjusts_the_previous_setpoint_proposal(self):
        self.assertEqual(self.propose('把客厅空调调到24度')['actions'][0]['data'], {'temperature': 24})

        result = self.propose('再调高一度')

        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['actions'], [
            dict(entity_id='climate.living', service='climate.set_temperature', data={'temperature': 25}),
        ])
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

    def test_colloquial_commands_still_bind_the_named_room_and_value(self):
        examples = [
            ('麻烦点亮起居室的照明吧', 'light.living', 'light.turn_on', {}),
            ('给我把玄关照明熄掉一下吧', 'light.entry', 'light.turn_off', {}),
            ('阅读灯亮度调成三成', 'light.reading', 'light.turn_on', {'brightness_pct': 30}),
            ('客厅空调设到二十五点五度', 'climate.living', 'climate.set_temperature', {'temperature': 25.5}),
            ('把书房窗帘开到一半', 'cover.study', 'cover.set_cover_position', {'position': 50}),
            ('请给厨房灯开一下，再把卧房的灯关掉', 'light.kitchen', 'light.turn_on', {}),
        ]
        for phrasing, entity, service, data in examples:
            with self.subTest(phrasing=phrasing):
                card = self.propose(phrasing)
                self.assertEqual(card['status'], 'awaiting_confirmation')
                self.assertEqual(card['actions'][0], dict(entity_id=entity, service=service, data=data))
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_room_and_device_colloquialisms_resolve_only_inside_the_catalog(self):
        cases = [
            ('把起居室的顶灯打开', 'light.living', 'light.turn_on', {}),
            ('玄关那盏灯给我灭一下', 'light.entry', 'light.turn_off', {}),
            ('把阅读区的窗帘拉开', 'cover.study', 'cover.open_cover', {}),
            ('做完饭了，灶台那边的灯关掉', 'light.kitchen', 'light.turn_off', {}),
        ]
        for text, entity, service, data in cases:
            with self.subTest(text=text):
                result = self.propose(text)
                self.assertEqual(result['status'], 'awaiting_confirmation')
                self.assertEqual(result['actions'], [dict(entity_id=entity, service=service, data=data)])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_plain_numeric_light_settings_are_percent_values_only_with_light_context(self):
        cases = [
            ('客厅顶灯亮度设成65%', 'light.living', 65),
            ('厨房灯调到80', 'light.kitchen', 80),
            ('阳台灯设成15%', 'light.patio', 15),
            ('厨房灯亮度40', 'light.kitchen', 40),
        ]
        for text, entity, brightness in cases:
            with self.subTest(text=text):
                result = self.propose(text)
                self.assertEqual(result['status'], 'awaiting_confirmation')
                self.assertEqual(result['actions'], [
                    dict(entity_id=entity, service='light.turn_on', data={'brightness_pct': brightness}),
                ])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_relative_values_use_the_platform_brightness_or_temperature(self):
        cases = [
            ('阅读灯现在30%，帮我调亮一点', 'light.reading', 'light.turn_on', {'brightness_pct': 40}),
            ('客厅顶灯70%太亮了，再低一些', 'light.living', 'light.turn_on', {'brightness_pct': 60}),
            ('客厅空调现在24度，帮我调低两度', 'climate.living', 'climate.set_temperature', {'temperature': 22}),
            ('卧室灯现在90%，再亮一点', 'light.bedroom', 'light.turn_on', {'brightness_pct': 100}),
            ('厨房灯现在50%，调暗一点', 'light.kitchen', 'light.turn_on', {'brightness_pct': 40}),
            ('阅读灯现在20%，再亮一些', 'light.reading', 'light.turn_on', {'brightness_pct': 30}),
            ('客厅顶灯现在80%，调暗一点', 'light.living', 'light.turn_on', {'brightness_pct': 70}),
            ('客厅空调现在22度，调高一度', 'climate.living', 'climate.set_temperature', {'temperature': 23}),
            ('厨房灯现在60%，再暗一点', 'light.kitchen', 'light.turn_on', {'brightness_pct': 50}),
            ('阅读灯现在50%，亮度提高十个百分点', 'light.reading', 'light.turn_on', {'brightness_pct': 60}),
        ]
        baselines = (30, 70, 24, 90, 50, 20, 80, 22, 60, 50)
        for (text, entity, service, data), baseline in zip(cases, baselines, strict=True):
            with self.subTest(text=text):
                key, = data
                self.app.controller.client.call_service(entity, service, {key: baseline})
                calls = self.app.controller.client.calls
                result = self.propose(text)
                self.assertEqual(result['status'], 'awaiting_confirmation')
                self.assertEqual(result['actions'], [dict(entity_id=entity, service=service, data=data)])
                self.assertEqual(self.app.controller.client.calls, calls)

        result = self.propose('厨房灯现在80%，再亮一点')
        self.assertEqual(result['actions'][0]['data'], {'brightness_pct': 70})

    def test_explicit_negated_targets_are_excluded_from_the_proposal(self):
        cases = [
            ('打开书房阅读灯，客厅灯别动', ['light.reading']),
            ('把阅读灯关了，别碰客厅顶灯', ['light.reading']),
            ('只开厨房灯，其他灯都别动', ['light.kitchen']),
            ('阳台插座别断电，把阳台灯关掉', ['light.patio']),
            ('打开厨房灯，卧室灯不要动', ['light.kitchen']),
            ('关掉阳台灯，别关门口灯', ['light.patio']),
            ('只把阅读灯关掉，其他设备都别动', ['light.reading']),
            ('关掉所有灯，阅读灯留着', [
                'light.living', 'light.patio', 'light.bedroom', 'light.kitchen',
                'light.bathroom', 'light.entry',
            ]),
            ('书房窗帘别动，把阅读灯打开', ['light.reading']),
        ]
        for text, expected_entities in cases:
            with self.subTest(text=text):
                result = self.propose(text)
                self.assertEqual(result['status'], 'awaiting_confirmation')
                self.assertEqual([action['entity_id'] for action in result['actions']], expected_entities)
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_colloquial_automation_and_reads_are_scoped(self):
        card = self.propose('过半小时，把书房窗帘拉开')
        self.assertEqual(card['delay_seconds'], 1800)
        self.assertEqual(card['actions'][0]['service'], 'cover.open_cover')
        card = self.propose('把书房窗帘的开度设为四成，三十秒之后再执行')
        self.assertEqual(card['delay_seconds'], 30)
        self.assertEqual(card['actions'][0]['data'], {'position': 40})
        self.app.controller.client.call_service('light.kitchen', 'light.turn_on', {})
        card = self.propose('如果厨房还有灯亮着，就把厨房灯关了')
        self.assertEqual(card['actions'][0]['entity_id'], 'light.kitchen')
        card = self.propose('厨房的灯现在还亮着几盏？')
        self.assertEqual(card['status'], 'read_only_report')
        self.assertEqual([item['entity_id'] for item in card['checklist']['observations']], ['light.kitchen'])
        for phrasing in ('厨房灯先别点亮', '如果厨房灯亮了就打开卧室灯',
                         '请点亮厨房灯，过一会再关闭卧室灯', '把阅读灯调成七成或八成'):
            with self.subTest(phrasing=phrasing):
                self.assertEqual(self.propose(phrasing)['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_relative_commands_use_the_lighting_and_thermostat_setpoints(self):
        self.app.controller.client.call_service('light.reading', 'light.turn_on', {'brightness_pct': 30})
        cases = [
            ('把阅读灯亮度提高十五个百分点', 'light.reading', 'light.turn_on', {'brightness_pct': 45}),
            ('客厅空调往下调两摄氏度', 'climate.living', 'climate.set_temperature', {'temperature': 21}),
            ('让书房的帘子只打开四分之一', 'cover.study', 'cover.set_cover_position', {'position': 25}),
        ]
        for text, entity, service, data in cases:
            with self.subTest(text=text):
                card = self.propose(text)
                self.assertEqual(card['actions'], [dict(entity_id=entity, service=service, data=data)])
        for text in ('客厅空调往下调二十度', '把阳台灯亮度提高二十个百分点', '让书房窗帘打开三分之一'):
            with self.subTest(text=text):
                self.assertEqual(self.propose(text)['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 1)

    def test_natural_read_requests_select_only_the_asked_sensor(self):
        for text in ('请问起居室现在多少摄氏度？', '起居室室温现在多少度？', '起居室室温现在多少？'):
            with self.subTest(text=text):
                card = self.propose(text)
                self.assertEqual(card['status'], 'read_only_report')
                self.assertEqual([item['entity_id'] for item in card['checklist']['observations']],
                                 ['sensor.living_temperature'])
        card = self.propose('玄关的门磁是开着的吗？')
        self.assertEqual(card['status'], 'read_only_report')
        self.assertEqual([item['entity_id'] for item in card['checklist']['observations']],
                         ['binary_sensor.front_door'])
        self.assertEqual(self.propose('书房现在多少度？')['status'], 'clarification')
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_property_queries_and_boolean_queries_keep_their_read_only_outcome(self):
        cases = [
            ('现在客厅温度是多少度？', 'read_only_report', 'sensor.living_temperature'),
            ('看看大门门磁现在是不是开着', 'read_only_report', 'binary_sensor.front_door'),
            ('大门门磁关着吗？', 'read_only_report', 'binary_sensor.front_door'),
            ('客厅空调现在设定多少度', 'device_state', 'climate.living'),
            ('书房窗帘现在开度多少', 'device_state', 'cover.study'),
            ('看看书房窗帘现在开多少', 'device_state', 'cover.study'),
            ('大门门磁现在什么状态', 'device_state', 'binary_sensor.front_door'),
        ]
        for text, status, entity in cases:
            with self.subTest(text=text):
                result = self.propose(text)
                self.assertEqual(result['status'], status)
                if status == 'device_state':
                    self.assertEqual(result['device']['entity_id'], entity)
                else:
                    self.assertEqual([item['entity_id'] for item in result['checklist']['observations']], [entity])
                self.assertEqual(result['actions'], [])
        result = self.propose('现在家里哪些灯还亮着？')
        self.assertEqual(result['status'], 'read_only_report')
        self.assertEqual(result['actions'], [])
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

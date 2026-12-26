"""Compositional syntax must stay grounded in the actual installed catalog."""
import json
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from checklist import evaluate_cloud_candidate
from evaluate_household import read_cases
from web_demo import DemoApp


class CompositionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = DemoApp(self.root, 'operator-key', 'tool-key')

    def test_frozen_development_data(self):
        cases, digest = read_cases(Path(__file__).resolve().parents[1] / 'examples' /
                                   'household_compositional_v2.jsonl')
        self.assertEqual(len(cases), 60)
        self.assertEqual(digest, '57594fdfae0520a25e464d7a58c426cb861290b65019bed539525f3fed0314ef')

    def test_custom_rooms_multiple_lights_and_missing_area(self):
        catalog = [dict(entity_id=f'light.studio{idx}', name=f'壁灯{idx}', room=room, kind='light',
                        aliases=[], available=True)
                   for idx, room in enumerate(['展厅', '展厅', '走廊', '操作间'])]
        states = {d['entity_id']: dict(state='on', attributes={'brightness': 102}, last_updated='initial')
                  for d in catalog}
        fresh = self.root / 'custom'
        fresh.mkdir()
        for path, data in [('catalog.json', catalog), ('software_states.json', states)]:
            (fresh / path).write_text(json.dumps(data), encoding='utf8')
        app = DemoApp(fresh, 'operator-key', 'tool-key')
        protected = {'light.studio0', 'light.studio1', 'light.studio3'}
        for text in ['除展厅和操作间外，全部灯都关掉', '关闭所有灯，展厅和操作间除外']:
            with self.subTest(text=text):
                card = app.operator_proposal(text, 'session')
                self.assertEqual(card['status'], 'awaiting_confirmation')
                self.assertFalse(protected & {a['entity_id'] for a in card['actions']})
                self.assertTrue(protected <= {a['entity_id'] for a in card['checklist']['preserved']})
                self.assertIn('light.studio2', {a['entity_id'] for a in card['actions']})
        for text in ['除展厅和未知区外，所有灯都关上', '展厅的灯再调亮两个百分点']:
            self.assertEqual(app.operator_proposal(text, 'other')['status'], 'clarification')
        self.assertEqual(app.controller.client.calls, 0)

    def test_relative_adjustments_bind_live_values_and_require_confirmation(self):
        for baseline, delta, goal in [(30, '再加十八个百分点', 48), (70, '再往下调九个百分点', 61)]:
            self.app.controller.client.call_service('light.bedroom', 'light.turn_on', {'brightness_pct': baseline})
            calls = self.app.controller.client.calls
            result = self.app.operator_proposal('请把卧室的灯亮度' + delta, 'test')
            self.assertEqual(result['actions'], [dict(entity_id='light.bedroom', service='light.turn_on',
                                                      data={'brightness_pct': goal})])
            self.assertEqual(self.app.controller.client.calls, calls)

    def test_no_action_on_conflicts_mixed_units_omissions_or_unsupported_conditions(self):
        for text in ('把卧室灯提高一度半', '书房别动，打开阅读灯', '请把客厅空调调低半度半',
                     '如果我在家，把空调再降低一度半', '别把空调调高半度', '再过三分钟把空调温度上调一度',
                     '除卧室和外，其他灯都关闭', '把灯亮度增加三个百分点', '空调高两度吗？'):
            with self.subTest(text=text):
                card = self.app.operator_proposal(text, text)
                self.assertFalse(card.get('actions') or card.get('batches'))
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_remote_proposal_cannot_expand_scope_or_control_in_reply_to_question(self):
        for text, target, service in (
                ('厨房和书房除外，全屋关灯', 'light.reading', 'light.turn_off'),
                ('别关厨房灯，其他灯都关掉', 'light.entry', 'light.turn_on'),
                ('除客厅和未知区外，其他灯全都关闭', 'light.entry', 'light.turn_off'),
                ('门口的灯现在亮不亮？', 'light.entry', 'light.turn_on')):
            with self.subTest(text=text):
                candidate = dict(result_kind='proposal', actions=[dict(entity_id=target, service=service, data={})])
                card = evaluate_cloud_candidate(text, candidate, self.app.controller, self.app.inventory)
                self.assertEqual(card['status'], 'clarification')
                self.assertEqual(card['actions'], [])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_entry_light_query_does_not_also_read_door_contact(self):
        result = self.app.operator_proposal('请问门口灯开着没有？', 'read')
        self.assertEqual([v['entity_id'] for v in result['checklist']['observations']], ['light.entry'])
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_negation_condition_and_unparsed_tail_do_not_create_immediate_actions(self):
        commands = ('把客厅空调调高半度', '把阅读灯的亮度降低八个百分点', '关掉全屋的灯，除了门口灯')
        prefixes = ('今天别', '先不要', '明天', '等到下周', '如果有人就', '有人不许', '不要以为我想',
                    '不要', '我没说要', '我只是问能不能', '取消', '拒绝', '不准', '别再')
        tails = ('但别执行', '吗', '？我只是问问', '，除非我同意', '，明天再执行', '，停止',
                 '，别执行', '，取消', '，暂时别动', '，过一分钟再做')
        cases = [prefix + cmd for prefix, cmd in product(prefixes, commands)]
        cases += [cmd + tail for cmd, tail in product(commands, tails)]
        cases += ['厨房别动，关闭厨房灯', '全屋灯关掉，除了并不存在的房间', '别关卧室灯，关掉卧室灯',
                  '别关厨房灯，其他灯都开了', '打开厨房灯，别关厨房灯', '把全屋的灯关掉，别碰书房和外边',
                  '把全屋的灯关掉，书房和未知区域不要动']
        for text in cases:
            with self.subTest(text=text):
                result = self.app.operator_proposal(text, text)
                self.assertFalse(result.get('actions') or result.get('batches'))
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_coordinated_rooms_and_explicit_sensor_queries(self):
        card = self.app.operator_proposal('起居室和书房的灯都打开，卧室不用动', 'turn1')
        self.assertEqual([a['entity_id'] for a in card['actions']], ['light.living', 'light.reading'])
        read = self.app.operator_proposal('别碰设备，查一下玄关门磁和起居室温度', 'turn2')
        self.assertEqual(read['status'], 'read_only_report')
        self.assertEqual({a['entity_id'] for a in read['checklist']['observations']},
                         {'binary_sensor.front_door', 'sensor.living_temperature'})
        self.assertEqual(self.app.controller.client.calls, 0)

    def test_colliding_contact_alias_requires_clarification_and_does_not_leak_other_sensor(self):
        rear = 'binary_sensor.rear_contact'
        front = self.app.inventory.extra_states['binary_sensor.front_door']
        self.app.inventory.extra_states[rear] = dict(
            front, entity_id=rear, name='后门门磁', aliases=['入户门'], room='后院')
        ambiguous = self.app.operator_proposal('入户门现在开没开吗？', 'visitor')
        self.assertEqual(ambiguous['status'], 'clarification')
        self.assertFalse(ambiguous.get('actions'))
        exact = self.app.operator_proposal('看看后门门磁是不是还开着呀？', 'owner')
        self.assertEqual(exact['status'], 'read_only_report')
        self.assertEqual([item['entity_id'] for item in exact['checklist']['observations']], [rear])
        self.assertEqual(self.app.controller.client.calls, 0)

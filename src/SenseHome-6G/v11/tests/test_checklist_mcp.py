"""Comprehensive tests for dynamic checklists, layered guardrails, MCP server, and care copilot."""
from contextlib import closing
import tempfile
import unittest

from checklist import evaluate_cloud_candidate
from web_demo import DemoApp


class ChecklistAndMCPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = DemoApp(self.directory.name, 'operator-secret', 'tool-secret')

    def test_leave_home_dynamic_checklist_and_skipped_state_drift_rejection(self):
        self.app.apply_demo_preset({'preset': 'leave_home_ready'})
        query = '我要出门了，帮我把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。'
        card = self.app.operator_proposal(query, 'alice')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        self.assertEqual([a['entity_id'] for a in card['actions']], ['light.reading'])
        self.assertEqual([s['entity_id'] for s in card['checklist']['skipped']], ['light.patio'])
        self.assertIn('light.living', [p['entity_id'] for p in card['checklist']['preserved']])
        obs = {o['entity_id']: o for o in card['checklist']['observations']}
        self.assertEqual(obs['binary_sensor.front_door']['state'], 'on')
        self.assertIn('RULE-001', card['rule_refs'])
        self.assertIn('RULE-002', card['rule_refs'])
        self.assertIn('RULE-003', card['rule_refs'])

        # Flip the SKIPPED light (light.patio: off -> on) before confirmation.
        drift = self.app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': 'light.patio'})
        self.assertEqual(drift['new_state'], 'on')
        with self.assertRaises(ValueError) as ctx:
            self.app.confirm({
                'proposal_id': card['proposal_id'],
                'digest': card['digest'],
                'request_id': 'req-drift-1',
                'confirmed': True,
            }, owner='alice')
        self.assertIn('dependency changed', str(ctx.exception))

    def test_same_utterance_all_off_produces_read_only_report(self):
        self.app.apply_demo_preset({'preset': 'leave_home_all_off'})
        query = '我先出门，室友还在客厅，按平时的离家约定检查一下'
        reply = self.app.operator_proposal(query, 'alice')
        self.assertEqual(reply['status'], 'read_only_report')
        self.assertEqual(reply['actions'], [])
        self.assertIn('light.living', [p['entity_id'] for p in reply['checklist']['preserved']])
        self.assertEqual(reply['checklist']['observations'][0]['state'], 'off')

    def test_leave_home_reads_named_contact_with_native_ha_entity_id(self):
        self.app.apply_demo_preset({'preset': 'leave_home_ready'})
        extras = self.app.inventory.extra_states
        default = extras.pop('binary_sensor.front_door')
        door = 'binary_sensor.entry_test_contact'
        extras[door] = dict(default, entity_id=door, name='门磁', aliases=['入户门磁'])
        unrelated = 'binary_sensor.entry_cabinet_contact'
        extras[unrelated] = dict(default, entity_id=unrelated, name='鞋柜门磁', aliases=[], state='off')
        text = '我要出门了，帮我把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。'
        actions = [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}]
        candidate = {'result_kind': 'proposal', 'intent_type': 'leave_home', 'actions': actions,
                     'checklist': {'observations': []}}

        for route, card in (
            ('local', self.app.operator_proposal(text, 'alice')),
            ('cloud', evaluate_cloud_candidate(text, candidate, self.app.controller, self.app.inventory)),
        ):
            with self.subTest(route=route):
                self.assertEqual(card['status'], 'awaiting_confirmation')
                self.assertEqual(card['actions'], actions)
                self.assertIn('RULE-003', card['rule_refs'])
                self.assertEqual(
                    [(item['entity_id'], item['state'], item['access'])
                     for item in card['checklist']['observations']],
                    [(door, 'on', 'read_only')],
                )

        del extras[door]
        card = self.app.operator_proposal(text, 'alice')
        self.assertEqual(card['checklist']['observations'], [])

    def test_household_leave_home_grounds_cloud_actions_against_local_checklist(self):
        self.app.apply_demo_preset({'preset': 'leave_home_ready'})
        text = '我要出门了，帮我把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。'

        class HouseholdWorkflow:
            mode = 'household'
            include_study = True

            def __call__(self, query, context, *, home_context):
                refs = {row['room']: row['ref'] for row in home_context['candidates'] if row['kind'] == 'light'}
                rooms = ('书房', '阳台') if self.include_study else ('阳台',)
                return {'intent': {
                    'schema_version': 1, 'kind': 'control', 'condition': {'state': 'on'},
                    'steps': [{'select': {'ref': refs[room]}, 'operation': 'off'} for room in rooms],
                    'exclude': [{'ref': refs['客厅']}],
                }}

        workflow = self.app.workflow = HouseholdWorkflow()
        client = self.app.controller.client
        dispatches = client.calls
        with self.subTest(candidate='matched'):
            card = self.app.operator_proposal(text, 'alice')
            self.assertEqual(card['status'], 'awaiting_confirmation')
            self.assertEqual(card['planning_origin'], 'agentarts_intent')
            self.assertEqual(card['actions'], [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}])
            checklist = card['checklist']
            self.assertEqual([item['entity_id'] for item in checklist['skipped']], ['light.patio'])
            self.assertEqual({item['entity_id'] for item in checklist['preserved']}, {'light.living', 'climate.living'})
            self.assertEqual([(item['entity_id'], item['state']) for item in checklist['observations']],
                             [('binary_sensor.front_door', 'on')])
            self.assertIn('light.patio', checklist['watched_dependencies'])
            self.assertEqual(client.calls, dispatches)
            self.app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': 'light.patio'})
            dispatches = client.calls
            with self.assertRaisesRegex(ValueError, 'dependency changed'):
                self.app.confirm({'proposal_id': card['proposal_id'], 'digest': card['digest'],
                                  'request_id': 'req-cloud-drift', 'confirmed': True}, owner='alice')
            self.assertEqual(client.calls, dispatches)

        with self.subTest(candidate='missing required action'):
            self.app.apply_demo_preset({'preset': 'leave_home_ready'})
            dispatches = client.calls
            workflow.include_study = False
            card = self.app.operator_proposal(text, 'alice')
            self.assertEqual(card['status'], 'clarification')
            self.assertEqual(card['actions'], [])
            self.assertEqual(client.calls, dispatches)

    def test_edge_guardrail_blocks_hallucinated_cloud_exclusions_and_readonly_targets(self):
        self.app.apply_demo_preset({'preset': 'leave_home_ready'})
        # Cloud LLM tries to turn off living room light despite "客厅别动"
        bad_exclusion = {
            'result_kind': 'proposal',
            'agent_role': 'leave-home-agent',
            'actions': [
                {'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}},
                {'entity_id': 'light.living', 'service': 'light.turn_off', 'data': {}},
            ],
            'reason': '关闭书房和客厅灯',
        }
        blocked = evaluate_cloud_candidate(
            '我要出门了，把书房灯关了，客厅别动', bad_exclusion, self.app.controller, self.app.inventory
        )
        self.assertEqual(blocked['status'], 'clarification')
        self.assertEqual(blocked['code'], 'guardrail_exclusion_blocked')
        self.assertEqual(blocked['actions'], [])

        # Cloud LLM tries to control read-only door sensor
        bad_readonly = {
            'result_kind': 'proposal',
            'agent_role': 'leave-home-agent',
            'actions': [{'entity_id': 'binary_sensor.front_door', 'service': 'switch.turn_off', 'data': {}}],
            'reason': '关闭门磁',
        }
        blocked_ro = evaluate_cloud_candidate(
            '帮我把入户门磁关掉', bad_readonly, self.app.controller, self.app.inventory
        )
        self.assertEqual(blocked_ro['status'], 'clarification')
        self.assertEqual(blocked_ro['code'], 'unsupported_action')

    def test_agentarts_direct_structured_candidate_flow_and_privacy_bypass(self):
        self.app.apply_demo_preset({'preset': 'leave_home_ready'})
        called = {'count': 0}

        def fake_workflow(text, context):
            called['count'] += 1
            return {
                'result_kind': 'proposal',
                'intent_type': 'leave_home',
                'agent_role': 'leave-home-agent',
                'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}],
                'reason': '依据 RULE-001/002/003 生成离家检查单',
                'rule_refs': ['RULE-001', 'RULE-002', 'RULE-003'],
                'checklist': {
                    'skipped': [{'entity_id': 'light.patio', 'reason': '已关闭'}],
                    'preserved': [{'entity_id': 'light.living', 'reason': '室友在客厅', 'rule_id': 'RULE-002'}],
                    'observations': [{'entity_id': 'binary_sensor.front_door'}],
                },
            }

        self.app.workflow = fake_workflow
        # Privacy request MUST NOT call cloud workflow
        priv = self.app.operator_proposal('不要上传云端，打开书房阅读灯', 'alice')
        self.assertEqual(called['count'], 0)
        self.assertEqual(priv['status'], 'awaiting_confirmation')
        self.assertIn('RULE-006', priv['rule_refs'])

        # Standard leave-home request goes through AgentArts direct return & edge guardrail
        cloud_card = self.app.operator_proposal('我先出门，室友还在客厅，按平时的离家约定检查一下', 'alice')
        self.assertEqual(called['count'], 1)
        self.assertEqual(cloud_card['status'], 'awaiting_confirmation')
        self.assertEqual(cloud_card['source'], 'agentarts')
        receipt = self.app.confirm({
            'proposal_id': cloud_card['proposal_id'],
            'digest': cloud_card['digest'],
            'request_id': 'req-cloud-1',
            'confirmed': True,
        }, owner='alice')
        self.assertEqual(receipt['status'], 'succeeded')
        self.assertEqual(self.app.inventory.get_device_state('light.reading')['state'], 'off')

    def test_mcp_server_protocol_and_zero_actuator_invariant(self):
        # Tool credential required on /mcp
        with self.assertRaises(PermissionError):
            self.app.dispatch('POST', '/mcp', {}, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}, 'operator', 'alice')

        init = self.app.dispatch('POST', '/mcp', {}, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}, 'tool', 'tool')
        self.assertEqual(init['result']['serverInfo']['name'], 'sensehome_mcp')

        listed = self.app.dispatch('POST', '/mcp', {}, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}}, 'tool', 'tool')
        tools = listed['result']['tools']
        names = {t['name'] for t in tools}
        self.assertEqual(len(tools), 6)
        self.assertIn('sensehome_list_devices', names)
        self.assertIn('sensehome_get_device_state', names)
        self.assertIn('sensehome_get_household_rules', names)
        self.assertIn('sensehome_get_care_incidents', names)
        self.assertIn('sensehome_get_sensing_status', names)
        self.assertIn('sensehome_validate_proposal', names)
        # Physical World Firewall invariant: NO confirm / execute / ack tool
        self.assertFalse(any('confirm' in n or 'execute' in n or 'ack' in n for n in names))
        self.assertTrue(all(t['annotations']['destructiveHint'] is False for t in tools))

        # Call tools
        dev_res = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
            'params': {'name': 'sensehome_list_devices', 'arguments': {'room': '书房', 'response_format': 'markdown'}},
        }, 'tool', 'tool')
        self.assertFalse(dev_res['result']['isError'])
        self.assertGreaterEqual(dev_res['result']['structuredContent']['count'], 2)

        state_res = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
            'params': {'name': 'sensehome_get_device_state', 'arguments': {'entity_ids': ['light.reading', 'binary_sensor.front_door']}},
        }, 'tool', 'tool')
        self.assertEqual(len(state_res['result']['structuredContent']['states']), 2)

        rules_res = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
            'params': {'name': 'sensehome_get_household_rules', 'arguments': {'query': '客厅'}},
        }, 'tool', 'tool')
        self.assertGreaterEqual(rules_res['result']['structuredContent']['total'], 1)

        # Resources
        res_read = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 6, 'method': 'resources/read',
            'params': {'uri': 'sensehome://rules/care-sop'},
        }, 'tool', 'tool')
        self.assertIn('SOP-001', res_read['result']['contents'][0]['text'])

    def test_care_copilot_advisory_and_demo_preset_boundary(self):
        incident = self.app.care.create_event('sos_test_01', area_id='卧室')
        advisory = self.app.advise_care_incident(incident['id'])
        self.assertEqual(advisory['severity'], 'high')
        self.assertIn('SOP-001', advisory['sop_refs'])
        self.assertTrue(advisory['recommended_steps'])

        # Demo preset must be blocked if mode is home-assistant
        self.app.controller.mode = 'home-assistant'
        with self.assertRaises(PermissionError):
            self.app.apply_demo_preset({'preset': 'leave_home_ready'})

    def test_audit_hardening_readonly_intent_leave_direction_privacy_provenance_and_mcp_strictness(self):
        # 1. Read-only query cannot be hijacked by cloud candidate with actions
        hijack_read = {
            'result_kind': 'proposal',
            'agent_role': 'inspection-agent',
            'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_on', 'data': {}}],
            'reason': '越权顺便开灯',
        }
        res_ro = evaluate_cloud_candidate('查看入户门磁的状态', hijack_read, self.app.controller, self.app.inventory)
        self.assertEqual(res_ro['status'], 'clarification')
        self.assertEqual(res_ro['code'], 'guardrail_readonly_intent_violation')

        # 2. Pure leave-home check cannot turn ON a light
        hijack_leave = {
            'result_kind': 'proposal',
            'agent_role': 'leave-home-agent',
            'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_on', 'data': {}}],
            'reason': '离家反而开灯',
        }
        res_leave = evaluate_cloud_candidate('我先出门，按平时的离家约定检查一下', hijack_leave, self.app.controller, self.app.inventory)
        self.assertEqual(res_leave['status'], 'clarification')
        self.assertEqual(res_leave['code'], 'guardrail_leave_home_direction_violation')

        # 3. read_only_report with actions is rejected
        bad_report = {
            'result_kind': 'read_only_report',
            'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}],
            'reason': '矛盾类型',
        }
        self.assertEqual(
            evaluate_cloud_candidate('打开书房阅读灯', bad_report, self.app.controller, self.app.inventory)['code'],
            'invalid_candidate',
        )

        # 4. no_upload preserves exact original request_text and privacy_policy='no_upload' in SQLite
        import json
        import sqlite3
        original = '不要上传云端，打开书房阅读灯'
        card = self.app.operator_proposal(original, 'alice')
        self.assertEqual(card['status'], 'awaiting_confirmation')
        with closing(sqlite3.connect(self.app.controller.proposals.path)) as db:
            stored = json.loads(db.execute('SELECT card FROM proposals WHERE id=?', (card['proposal_id'],)).fetchone()[0])
        self.assertEqual(stored['request_text'], original)
        self.assertEqual(stored['metadata']['privacy_policy'], 'no_upload')

        # 5. MCP notifications return None, boolean limit rejected, unknown additionalProperties rejected
        notif = self.app.dispatch('POST', '/mcp', {}, {'jsonrpc': '2.0', 'method': 'notifications/cancelled'}, 'tool', 'tool')
        self.assertIsNone(notif)

        bool_limit = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call',
            'params': {'name': 'sensehome_list_devices', 'arguments': {'limit': True}},
        }, 'tool', 'tool')
        self.assertTrue(bool_limit['result']['isError'])

        extra_prop = self.app.dispatch('POST', '/mcp', {}, {
            'jsonrpc': '2.0', 'id': 11, 'method': 'tools/call',
            'params': {'name': 'sensehome_list_devices', 'arguments': {'unexpected_field': 1}},
        }, 'tool', 'tool')
        self.assertTrue(extra_prop['result']['isError'])

        # 6. Devices include_states=1 & invalid drift entity ValueError
        devs_with_states = self.app.dispatch('GET', '/api/v1/devices', {'include_states': ['1']}, {}, 'operator', 'alice')
        self.assertIn('light.reading', devs_with_states['states'])
        with self.assertRaises(ValueError):
            self.app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': 'camera.front_door'})

    def test_step10_explicit_readonly_query_and_agentarts_fenced_sse_parsing(self):
        from unittest.mock import patch
        from agentarts import AgentArtsWorkflow

        # 1. Step 10 Scenario 2 exact query works locally as targeted read-only report
        q_ro = '只检查入户门磁和客厅温度，报告状态，不要执行操作。'
        reply = self.app.operator_proposal(q_ro, 'alice')
        self.assertEqual(reply['status'], 'read_only_report')
        self.assertEqual(reply['actions'], [])
        obs_ids = {o['entity_id'] for o in reply['checklist']['observations']}
        self.assertEqual(obs_ids, {'binary_sensor.front_door', 'sensor.living_temperature'})

        # 2. Cloud candidate injecting actions into Step 10 Scenario 2 is hard-blocked
        hijack = {
            'result_kind': 'proposal',
            'agent_role': 'inspection-agent',
            'actions': [{'entity_id': 'light.reading', 'service': 'light.turn_off', 'data': {}}],
            'reason': '幻觉越权关灯',
        }
        blocked = evaluate_cloud_candidate(q_ro, hijack, self.app.controller, self.app.inventory)
        self.assertEqual(blocked['status'], 'clarification')
        self.assertEqual(blocked['code'], 'guardrail_readonly_intent_violation')

        # 3. AgentArtsWorkflow parses Markdown-fenced JSON + auto-fallback outputs.proposal
        adapter = AgentArtsWorkflow('https://example.com/run', 'runtime-key', result_path='proposal')
        fenced_body = (
            '{"outputs":{"proposal":"```json\\n{\\"result_kind\\":\\"read_only_report\\",\\"actions\\":[],'
            '\\"reason\\":\\"ok\\"}\\n```"}}'
        ).encode('utf-8')
        with patch('agentarts.request_response', return_value=(200, {}, 'OK', fenced_body)):
            parsed = adapter(q_ro, '')
        self.assertEqual(parsed['result_kind'], 'read_only_report')
        self.assertEqual(adapter.last_trace['resolved_path'], 'outputs.proposal')
        self.assertEqual(adapter.last_trace['response_format'], 'json')

        # 4. AgentArtsWorkflow parses SSE stream frames & array index paths
        sse_body = (
            'event: message\n'
            'data: {"delta":"thinking"}\n\n'
            'data: {"outputs":[{"proposal":{"result_kind":"read_only_report","actions":[],"reason":"sse ok"}}]}\n\n'
            'data: [DONE]\n\n'
        ).encode('utf-8')
        sse_adapter = AgentArtsWorkflow('https://example.com/run', 'runtime-key', result_path='outputs.0.proposal')
        with patch('agentarts.request_response', return_value=(200, {}, 'OK', sse_body)):
            sse_parsed = sse_adapter(q_ro, '')
        self.assertEqual(sse_parsed['reason'], 'sse ok')
        self.assertEqual(sse_adapter.last_trace['response_format'], 'sse')


if __name__ == '__main__':
    unittest.main()

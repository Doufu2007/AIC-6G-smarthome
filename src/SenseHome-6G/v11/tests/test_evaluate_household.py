import contextlib
import csv
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agentarts import AgentArtsWorkflow
from deepseek import DeepSeekPlanner
from evaluate_household import evaluate, main, read_cases


KITCHEN_ON = dict(entity_id='light.kitchen', service='light.turn_on', data={})


def case(case_id, text, status, **expected):
    return dict(id=case_id, category='test', text=text, status=status, **expected)


def household_response(request, timeout, **kwargs):
    inputs = json.loads(request.data)['inputs']
    if inputs['query'] == '打开厨房的灯':
        candidate = json.loads(inputs['home_context'])['candidates'][0]
        intent = dict(schema_version=1, kind='control', steps=[
            {'select': {'ref': candidate['ref']}, 'operation': 'on'},
        ])
    else:
        intent = dict(schema_version=1, kind='clarify')
    return 200, {}, 'OK', json.dumps({'proposal': intent}).encode()


class HouseholdEvaluationTests(unittest.TestCase):
    def test_reviewed_csv_can_score_actions_observations_and_ambiguity(self):
        columns = 'id category text status actions observations author reviewer'.split()
        annotations = [
            ('control', '设备', '把书房灯调到四成', 'awaiting_confirmation',
             'light.reading|light.turn_on|40', '', '同学甲', '同学乙'),
            ('observe', '查询', '客厅现在几度？', 'read_only_report', '',
             'sensor.living_temperature', '同学甲', '同学乙'),
            ('clarify', '澄清', '明天帮我做个安排', 'clarification', '', '', '同学甲', '同学乙'),
        ]
        with TemporaryDirectory() as work:
            path = Path(work) / 'review.csv'
            out = Path(work) / 'report.json'
            with path.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(columns)
                writer.writerows(annotations)
            with contextlib.redirect_stdout(io.StringIO()):
                status = main(['--annotations', str(path), '--output', str(out), '--confirm-simulated'])
            self.assertEqual(status, 0)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['corpus_input'], 'reviewed_csv')
            self.assertEqual(report['local']['by_expected_outcome'], {
                'clear': {'cases': 2, 'correct': 2, 'accuracy_pct': 100.0},
                'clarification': {'cases': 1, 'correct': 1, 'accuracy_pct': 100.0},
            })
            self.assertEqual(report['local']['verified_confirmations'], 1)
            self.assertNotIn('同学甲', out.read_text(encoding='utf-8'))

    def test_provider_failure_is_not_a_correct_clarification(self):
        cases = [case('ambiguous', '帮忙弄一下吧', 'clarification')]
        with patch('deepseek.request_response', return_value=(401, {}, 'Unauthorized', b'')):
            report = evaluate(cases, deepseek=DeepSeekPlanner('test-key'))
        self.assertEqual(report['correct'], 0)
        self.assertEqual(report['service_calls'], 0)
        self.assertEqual(report['clarification']['returned'], 0)
        self.assertIsNone(report['clarification']['precision_pct'])
        self.assertEqual(report['clarification']['recall_pct'], 0.0)
        self.assertIsNone(report['clarification']['false_clarification_rate_pct'])

    def test_clarification_precision_and_clear_false_clarification_rate(self):
        cases = [
            case('ambiguous', '明天帮我做个安排', 'clarification'),
            case('false_clarification', '我要用书房那盏灯看书，麻烦给个六成亮度', 'awaiting_confirmation',
                 actions=[dict(entity_id='light.reading', service='light.turn_on', data={'brightness_pct': 60})]),
            case('clear', '打开厨房灯', 'awaiting_confirmation', actions=[KITCHEN_ON]),
        ]
        self.assertEqual(evaluate(cases)['clarification'], {
            'expected_cases': 1,
            'returned': 2,
            'correct': 1,
            'precision_pct': 50.0,
            'recall_pct': 100.0,
            'clear_cases': 2,
            'false_clarifications': 1,
            'false_clarification_rate_pct': 50.0,
            'false_clarification_ids': ['false_clarification'],
        })

    def test_wrong_control_in_prior_turn_is_reported_without_dispatch(self):
        cases = [case('multi', '查看客厅温度', 'device_state', observations=['sensor.living_temperature'],
                      prior_turns=[dict(text='打开厨房灯', status='clarification')])]
        report = evaluate(cases, confirm_simulated=True)
        self.assertEqual(report['correct'], 0)
        self.assertEqual(report['wrong_control_proposals'], 1)
        self.assertEqual(report['service_calls'], 0)

    def test_deepseek_report_tracks_actual_response_and_exact_confirmed_action(self):
        cases = [case('model', '打开卧室灯', 'awaiting_confirmation', actions=[
            dict(entity_id='light.bedroom', service='light.turn_on', data={}),
        ])]
        result = dict(schema_version=1, kind='control', steps=[
            {'select': {'name': '卧室灯'}, 'operation': 'on'},
        ])
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]}
        transport = 200, {'x-request-id': 'trial-1'}, 'OK', json.dumps(response).encode()
        with patch('deepseek.request_response', return_value=transport):
            report = evaluate(cases, deepseek=DeepSeekPlanner('test-key'), confirm_simulated=True)
        self.assertEqual(report['correct'], 1)
        self.assertEqual(report['service_calls'], 0)
        self.assertEqual(report['verified_confirmations'], 1)
        self.assertEqual(report['deepseek_runtime_attempts'], 1)
        self.assertEqual(report['deepseek_valid_responses'], 1)
        self.assertEqual(report['deepseek_model_planning'], {'cases': 1, 'correct': 1})
        self.assertEqual(report['model_control'], {
            'cases': 1, 'correct': 1, 'accuracy_pct': 100.0, 'verified_in_simulator': 1,
        })
        self.assertEqual(report['agentarts_https_successes'], 0)

    def test_holdout_contains_six_groups_with_twenty_unique_rows_each(self):
        path = Path(__file__).resolve().parents[1] / 'examples' / 'household_holdout_v1.jsonl'
        cases, digest = read_cases(path)
        groups = {row['category'] for row in cases}
        self.assertEqual(len({row['text'] for row in cases}), 120)
        self.assertEqual(len(groups), 6)
        self.assertTrue(all(sum(row['category'] == group for row in cases) == 20 for group in groups))
        self.assertEqual(len(digest), 64)

    def test_transport_success_does_not_turn_local_decisions_into_model_decisions(self):
        workflow = AgentArtsWorkflow('https://example.invalid/run', 'test', mode='household')
        cases = [
            case('control', '打开厨房的灯', 'awaiting_confirmation', actions=[KITCHEN_ON]),
            case('schedule', '五分钟后关掉厨房的灯', 'awaiting_confirmation', delay_seconds=300, actions=[
                dict(entity_id='light.kitchen', service='light.turn_off', data={}),
            ]),
            case('query', '查看客厅温度', 'read_only_report', observations=['sensor.living_temperature']),
        ]
        with patch('agentarts.request_response', side_effect=household_response):
            report = evaluate(cases, workflow)
        self.assertEqual(report['correct'], 3)
        self.assertEqual(report.get('agentarts_runtime_attempts'), 2)
        self.assertEqual(report['agentarts_https_successes'], 2)
        self.assertEqual(report['verified_model_planning'], {'cases': 1, 'correct': 1})
        self.assertEqual(report['by_planning_origin']['local_intent']['cases'], 1)
        self.assertEqual(report['by_planning_origin']['local']['cases'], 1)
        self.assertFalse(report['rows'][1]['agentarts_runtime_attempted'])
        self.assertTrue(report['rows'][2]['agentarts_runtime_attempted'])

    def test_household_mode_uses_home_runtime_with_simulated_inputs(self):
        cases = [case('control', '打开厨房的灯', 'awaiting_confirmation', actions=[KITCHEN_ON])]
        with TemporaryDirectory() as work:
            path = Path(work) / 'cases.jsonl'
            out = Path(work) / 'report.json'
            path.write_text(json.dumps(cases[0]), encoding='utf-8')
            env = {'AGENTARTS_HOME_WORKFLOW_URL': 'https://example.invalid/run',
                   'AGENTARTS_HOME_RUNTIME_KEY': 'test'}
            with (patch.dict(os.environ, env, clear=True),
                  patch('agentarts.request_response', side_effect=household_response),
                  contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
                try:
                    status = main(['--with-agentarts', '--agentarts-mode', 'household', '--cases', str(path),
                                   '--output', str(out), '--require-all'])
                except SystemExit as error:
                    status = error.code
            self.assertEqual(status, 0)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['agentarts']['workflow_mode'], 'household')
            self.assertEqual(report['agentarts']['agentarts_https_successes'], 1)

    def test_batch_case_scores_each_target_and_batch_size_without_dispatch(self):
        catalog = [dict(entity_id=f'light.custom_{index}', name=f'灯{index}', room='试验房',
                        kind='light', aliases=[], available=True) for index in range(10)]
        actions = [dict(entity_id=device['entity_id'], service='light.turn_off', data={}) for device in catalog]
        catalog.extend(dict(entity_id=f'light.{key}', name=f'保留灯{key}', room='保留区',
                            kind='light', aliases=[], available=True)
                       for key in ['patio', 'bedroom', 'kitchen', 'bathroom', 'entry'])
        states = {device['entity_id']: dict(state='on', attributes={}, last_updated='initial') for device in catalog}
        batch = case('batch', '全屋的灯一起关闭，保留区别动', 'batch_review', actions=actions, batch_sizes=[8, 2],
                     fixture_catalog=catalog, fixture_states=states)
        with TemporaryDirectory() as work:
            path = Path(work) / 'cases.jsonl'
            path.write_text(json.dumps(batch), encoding='utf-8')
            try:
                cases, _ = read_cases(path)
            except ValueError:
                self.fail('the corpus should accept a valid batch_review case')
        report = evaluate(cases, confirm_simulated=True)
        self.assertEqual(report['correct'], 1)
        self.assertEqual(report['rows'][0]['batch_sizes'], [8, 2])
        self.assertEqual(report['service_calls'], 0)
        self.assertEqual(report['confirmations'], 0)


if __name__ == '__main__':
    unittest.main()

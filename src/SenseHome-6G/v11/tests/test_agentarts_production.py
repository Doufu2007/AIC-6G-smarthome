import json
import threading
import unittest
from unittest.mock import patch

from agentarts import AgentArtsWorkflow, _parse_sse_response, _readonly_answer


def stream(*events):
    return '\n\n'.join('data: ' + json.dumps({'event': name, 'data': data})
                         for name, data in events)


def inspection():
    return dict(agent_role='inspection-agent', result_kind='read_only_report',
                actions=[], read_id='123abcdef0', observations=[
                    dict(entity_id='binary_sensor.front_door', state='off'),
                    dict(entity_id='sensor.living_temperature', state='24')])


class ProductionTests(unittest.TestCase):
    def test_workflow(self):
        data = dict(status=dict(desc='succeeded'),
                    outputs=dict(responseContent=json.dumps(inspection())))
        events = [('workflow_finished', data), ('end', {})]
        self.assertEqual(_parse_sse_response(stream(*events))['read_id'], '123abcdef0')
        for bad in [events[:-1], events + [('error', {})]]:
            with self.assertRaises(ValueError):
                _parse_sse_response(stream(*bad))
        data['status']['desc'] = 'failed'
        with self.assertRaises(ValueError):
            _parse_sse_response(stream(*events))

    def test_correction(self):
        a, b = inspection(), inspection()
        a['check'] = {'observations': a.pop('observations'), 'check.observations': None}
        def parse():
            return _readonly_answer(''.join('```json\n' + json.dumps(x) + '\n```' for x in (a, b)))
        self.assertEqual(len(parse()['checklist']['observations']), 2)
        for change in [{'actions': ['write']}, {'check.observations': []},
                       {'read_id': '1111111111'}, {'observations': []}]:
            b = dict(inspection(), **change)
            with self.assertRaises(ValueError):
                parse()

    def test_parallel(self):
        barrier = threading.Barrier(2)
        care = dict(agent_role='care-copilot-agent', result_kind='read_only_report',
                    actions=[], rule_refs=['SOP-002'])

        def reply(request, timeout):
            barrier.wait(timeout=3)
            answer = care if 'SOS' in json.loads(request.data)['query'] else inspection()
            return 200, {}, 'OK', stream(('workflow_end', {'answer': json.dumps(answer)}),
                                         ('task_end', {}), ('end', {})).encode()

        client = AgentArtsWorkflow('https://example.test/run', 'key', mode='agent')
        with patch('agentarts.request_response', side_effect=reply):
            self.assertEqual(client.parallel_inspection_care()['actions'], [])
            self.assertEqual(len({x['session_id'] for x in client.last_trace.values()}), 2)
            care['actions'] = ['write']
            with self.assertRaises(ValueError):
                client.parallel_inspection_care()
            self.assertEqual(client.last_trace, {})

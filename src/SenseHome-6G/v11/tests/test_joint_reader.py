import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from agentarts import AgentArtsWorkflow, READ_QUERIES
from web_demo import DemoApp


class JointTest(unittest.TestCase):
    def setUp(self):
        self.client=AgentArtsWorkflow('https://example.invalid','secret',mode='agent')
        self.care=dict(agent_role='care-copilot-agent',result_kind='read_only_report',actions=[],rule_refs=['SOP-002'])
        self.inspect=dict(agent_role='inspection-agent',result_kind='read_only_report',actions=[],
                          read_id='123abcdef0',observations=[dict(entity_id='binary_sensor.front_door',state='off'),
                                                           dict(entity_id='sensor.living_temperature',state='24')])

    def reply(self,req,timeout):
        item=dict(zip(READ_QUERIES,(self.inspect,self.care)))[json.loads(req.data)['query']]
        return 200,{},'OK',json.dumps(item).encode()

    def test_serial_control_and_invalid_results(self):
        with patch('agentarts.request_response',side_effect=self.reply):
            self.client.inspection_care(parallel=False)
            self.assertEqual(len(self.client.last_trace),2)
            for value in ('unknown','NaN',None,False):
                self.inspect['observations'][1]['state']=value
                with self.assertRaises(ValueError):
                    self.client.parallel_inspection_care()
                self.assertEqual(self.client.last_trace,{})

    def test_timeout_drops_both_late_results(self):
        gate=threading.Event()
        def slow(*args):
            gate.wait(2)
            return self.reply(*args)
        with patch('agentarts.request_response',side_effect=slow):
            try:
                with self.assertRaises(TimeoutError):
                    self.client.parallel_inspection_care(budget=.04)
                self.assertEqual(self.client.last_trace,{})
            finally:
                gate.set()

    def test_operator_fixed_scope(self):
        with tempfile.TemporaryDirectory() as d, patch('agentarts.request_response',side_effect=self.reply) as net:
            app=DemoApp(d,'operator','tool')
            body={'scenario':'inspection-care-read-only'}
            def post(role='operator',data=body):
                return app.dispatch('POST','/api/v1/inspection-care',{},data,role,'unit')
            with self.assertRaises(PermissionError):
                post()
            app.joint_reader=self.client
            with self.assertRaises(PermissionError):
                post('tool')
            with self.assertRaises(ValueError):
                post(data={'text':'ignored'})
            self.assertEqual(net.call_count,0)
            result=post()
            self.assertEqual(result['snapshot'],dict(door='off',temperature=24,rule='SOP-002'))
            self.assertEqual(result['actions'],[])
            self.assertEqual(net.call_count,2)
            self.care['tools_used']=['unexpected']
            with self.assertRaises(ValueError):
                post()

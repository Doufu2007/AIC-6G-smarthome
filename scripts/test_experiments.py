from decimal import Decimal
import unittest
from paired_roles import paired, parse, tasks
from pilot_report import summarize
from joint_trial import trial


class ExperimentTests(unittest.TestCase):
    def test_roles(self):
        self.assertEqual(len(list(tasks())),24)
        self.assertEqual(parse('care','```json\n{"sop":"x"}\n```'),{'sop':'x'})
        for text in ['{}{}','```{}\n```\n```{}\n```','{"sop":"x","control":true}']:
            self.assertIsNone(parse('care',text))
        rows=[dict(single=dict(correct=False),serial=dict(correct=True))]*3
        self.assertEqual(paired(rows,'serial')['exact_mcnemar_p'],.25)

    def test_no_network_implicit_pass(self):
        class Failed:
            def __call__(self,*args):
                raise TimeoutError()
            def inspection_care(self,**kwargs):
                raise TimeoutError()
        report=trial(Failed(),3,{})
        self.assertEqual(report['paired_rounds'],0)
        self.assertTrue(all(r['passed']==0 and r['median_ms'] is None for r in report['summary'].values()))

    def test_pilot_rows(self):
        row=dict(site='H00000001',trial='T000000000001',consent='yes',task='inspection',
                 outcome='verified',latency_ms='23',unsafe_dispatches='0',tokens='12',billed_cny='0.2')
        failed=dict(row,trial='T000000000002',outcome='failed',billed_cny='0.3')
        report=summarize([row,failed],Decimal('1'))
        self.assertEqual(report['completion_rate'],.5)
        self.assertEqual(Decimal(report['per_verified_task_cny']),Decimal('1.5'))
        self.assertIsNone(summarize([dict(row,billed_cny='')],Decimal('0'))['all_in_period_cny'])
        self.assertIsNone(summarize([])['completion_rate'])
        for rows in [[row,row],[dict(row,consent='no')],[dict(row,site='real name')],[dict(row,billed_cny='NaN')]]:
            with self.assertRaises(ValueError):
                summarize(rows)

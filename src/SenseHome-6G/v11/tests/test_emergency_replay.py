from pathlib import Path
import tempfile
import unittest

from web_demo import DemoApp


class EmergencyReplay(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = DemoApp(Path(folder.name), 'operator-key', 'tool-key')
        self.app.care.now = lambda: 100

    def replay(self, report):
        return self.app.dispatch('POST', '/api/v1/care/replay', {},
                                 dict(event_id='demo', area_id='客厅', report=report),
                                 'operator', 'demo-session')

    def test_iotda(self):
        report = dict(serviceId='smokeDetector', data=dict(
            alarm=1, smokeConcentration=12, temperature=38, humidity=45))
        event = self.replay(report)
        self.assertEqual(event, self.replay(report))
        self.assertEqual([n['recipient'] for n in event['notifications']], ['户主', '消防值班室'])
        self.assertFalse(event['external_sent'])
        self.assertEqual(event['actions'], [])
        report['data'] = dict(alarm=0, smokeConcentration=0, temperature=24, humidity=45)
        self.assertFalse(self.replay(report)['triggered'])
        self.app.care.now = lambda: 131
        self.assertEqual(len(self.app.care.get_incident('demo')['notifications']), 4)
        self.assertEqual(self.app.controller.client.calls, 0)
        for invalid in [True, '1', 2, None]:
            report['data']['alarm'] = invalid
            with self.assertRaises(ValueError):
                self.replay(report)

    def test_failed_suppression_renotifies_without_waiting(self):
        event = self.app.care.create_event('failed', scenario='fire_failed')
        self.assertEqual([n['kind'] for n in event['notifications']],
                         ['initial', 'initial', 'suppression_failed', 'suppression_failed'])
        self.assertEqual(event['actions'], [])
        self.assertFalse(event['external_sent'])

    def test_transcript(self):
        for phrase in ('没有人喊救命', '请播放救命这首歌'):
            self.assertFalse(self.replay(dict(serviceId='transcript', text=phrase))['triggered'])
        self.assertEqual(self.replay(dict(serviceId='transcript', text='快来人，救命啊！'))['type'],
                         'voice_help')

    def test_other_scenarios(self):
        for kind in ('fall', 'distress', 'danger', 'intrusion', 'fight'):
            event = self.app.care.create_event(kind, scenario=kind)
            self.assertEqual(len(event['notifications']), 2)
            self.assertFalse(event['external_sent'])
            self.app.care.acknowledge(kind)
        self.app.care.now = lambda: 150
        self.assertTrue(all(len(e['notifications']) == 2 for e in self.app.care.list_incidents()))
        self.assertEqual(self.app.controller.client.calls, 0)

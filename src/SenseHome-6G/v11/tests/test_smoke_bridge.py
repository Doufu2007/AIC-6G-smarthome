from types import SimpleNamespace as Obj
import unittest

from smoke_bridge import SmokeMonitor, _event_time


class SmokeTests(unittest.TestCase):
    def test_fresh_rising_edges_only(self):
        monitor = SmokeMonitor('virtual')
        inbox = []
        for second, value in [(0, 1), (1, 1), (2, 0), (1, 1), (3, 1), (4, 0), (5, 1)]:
            ts = f'20261215T1200{second:02d}Z'
            record = Obj(event_time=ts, properties={'alarm': value})
            shadow = Obj(device_id='virtual', shadow=[Obj(service_id='smokeDetector', reported=record)])
            monitor.ingest(shadow, _event_time(ts) + (31 if second == 5 else 0), inbox.append)
        self.assertEqual(len(inbox), 2)
        self.assertNotEqual(inbox[0]['event_id'], inbox[1]['event_id'])
        shadow.device_id = 'other'
        with self.assertRaises(ValueError):
            monitor.ingest(shadow, _event_time(ts), inbox.append)

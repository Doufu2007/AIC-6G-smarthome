from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import tempfile
import unittest

from controller import Controller
from iotda_adapter import IoTDAAdapter
from platform_execution import NotDispatched


CONFIG = {
    'project_id': 'bench-project',
    'region': 'cn-north-4',
    'devices': [
        {'entity_id': 'light.bench', 'device_id': 'bench-light', 'service_id': 'Light',
         'property': 'Power', 'command': 'SetPower', 'room': '实验室', 'name': '测试灯'},
        {'entity_id': 'sensor.bench_temperature', 'device_id': 'bench-sensor',
         'service_id': 'Environment', 'property': 'Temperature', 'room': '实验室', 'name': '温度传感器'},
    ],
}


class Client:
    def __init__(self):
        self.version = 1
        self.calls = []
        self.power = False
        self.reported_time = '20260101T000000Z'
        self.reported_online = True
        self.temperature = 22.5
        self.just_acknowledge = False

    def read_shadow(self, device):
        if device == 'bench-light':
            payload = SimpleNamespace(service_id='Light', version=self.version,
                                      desired=SimpleNamespace(properties={'Power': True}, event_time='20260101T000001Z'),
                                      reported=SimpleNamespace(properties={'Power': self.power},
                                                               event_time=self.reported_time))
        else:
            payload = SimpleNamespace(service_id='Environment', version=self.version, desired=None,
                                      reported=SimpleNamespace(properties={'Temperature': self.temperature},
                                                               event_time=self.reported_time))
        return SimpleNamespace(device_id=device, shadow=[payload])

    def send(self, device, service, command, params):
        self.calls.append((device, service, command, params))
        if not self.just_acknowledge:
            self.power = params['Power']
            self.reported_time = '20260101T000002Z'
            self.version += 1
        return SimpleNamespace(command_id='accepted')


class IoTDAAdapterTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc).timestamp()
        self.client = Client()
        self.adapter = IoTDAAdapter(CONFIG, self.client, now=lambda: self.now)

    def test_reads_only_recent_reported_values_and_filters_control(self):
        self.assertEqual(self.adapter.get_state('light.bench')['state'], 'off')
        self.assertEqual(self.adapter.get_state('sensor.bench_temperature')['state'], '22.5')
        self.assertEqual([item['entity_id'] for item in self.adapter.catalog()], ['light.bench'])
        with self.assertRaises(NotDispatched):
            self.adapter.call_service('sensor.bench_temperature', 'light.turn_on', {})
        self.now += 600
        self.assertEqual(self.adapter.get_state('light.bench')['state'], 'unavailable')
        with self.assertRaises(NotDispatched):
            self.adapter.call_service('light.bench', 'light.turn_on', {})
        self.assertEqual(self.client.calls, [])

    def test_confirm_requires_independent_newer_report_and_does_not_redispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = Controller(directory, self.adapter.catalog(), self.adapter,
                                    execution_options={'verify_timeout_seconds': 0.1, 'now': lambda: self.now})
            controller.proposals.now = lambda: self.now
            card = controller.propose('打开测试灯')
            self.assertEqual(card['status'], 'awaiting_confirmation')
            body = {'proposal_id': card['proposal_id'], 'digest': card['digest'],
                    'request_id': 'iotda-bench-1', 'confirmed': True}
            self.client.just_acknowledge = True
            self.assertEqual(controller.confirm(body)['status'], 'unknown')
            self.assertTrue(controller.confirm(body)['duplicate'])
            self.assertEqual(self.client.calls, [('bench-light', 'Light', 'SetPower', {'Power': True})])
            self.client.power = True
            self.client.reported_time = '20260101T000003Z'
            self.now += 1
            self.assertEqual(controller.reconcile(body['request_id'])['status'], 'verified_after_unknown')
            self.assertEqual(len(self.client.calls), 1)

    def test_huawei_sdk_decimal_shadow_sensor_values(self):
        self.client.temperature = Decimal('22.5')
        self.assertEqual(self.adapter.get_state('sensor.bench_temperature')['state'], '22.5')
        self.client.temperature = Decimal('NaN')
        self.assertEqual(self.adapter.get_state('sensor.bench_temperature')['state'], 'unavailable')

    def test_matching_report_from_before_dispatch_remains_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = Controller(directory, self.adapter.catalog(), self.adapter,
                                    execution_options={'verify_timeout_seconds': 0.1, 'now': lambda: self.now})
            controller.proposals.now = lambda: self.now
            card = controller.propose('打开测试灯')
            body = {'proposal_id': card['proposal_id'], 'digest': card['digest'],
                    'request_id': 'iotda-stale-report', 'confirmed': True}
            self.now += 3
            self.assertEqual(controller.confirm(body)['status'], 'unknown')
            self.client.reported_time = '20260101T000006Z'
            self.now += 1
            restarted = Controller(directory, self.adapter.catalog(), self.adapter,
                                   execution_options={'verify_timeout_seconds': 0.1, 'now': lambda: self.now})
            self.assertEqual(restarted.reconcile(body['request_id'])['status'], 'verified_after_unknown')
            self.assertEqual(len(self.client.calls), 1)

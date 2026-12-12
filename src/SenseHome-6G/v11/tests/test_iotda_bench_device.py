from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


TOPIC = '$oc/devices/bench_1/sys'
COMMAND = {'service_id': 'Light', 'command_name': 'SetPower', 'paras': {'Power': True}}


class IoTDABenchTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('iotda_bench_device'),
                             'the device-side IoTDA executable is missing')
        from iotda_bench_device import BenchDevice

        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.db = Path(workspace.name) / 'commands.db'
        self.time = datetime(2025, 4, 14, 1, 4, 5, tzinfo=timezone.utc)
        self.lamp = False
        self.writes = []
        self.device = BenchDevice('bench_1', self.db, self.read_light, self.set_light,
                                  lambda: 23.5, now=lambda: self.time)

    def read_light(self):
        return self.lamp

    def set_light(self, power):
        self.writes.append(power)
        self.lamp = power

    def test_accepts_huawei_secret_auth_example(self):
        from iotda_bench_device import mqtt_identity

        client_id, username, password = mqtt_identity('bench_1', '12345678', self.time)
        self.assertEqual(client_id, 'bench_1_0_0_2025041401')
        self.assertEqual(username, 'bench_1')
        self.assertEqual(password, 'c75150e6cb841417396819e4d2ee4358a416344a03a083e3a8567074ddec820a')

    def test_command_reports_observed_power_and_temperature_and_acknowledges_id(self):
        old = self.device.report()['services'][0]['properties']['StateId']
        publications = self.device.handle_command(
            TOPIC + '/commands/request_id=20250414-01', json.dumps(COMMAND).encode())
        self.assertEqual(self.writes, [True])
        self.assertEqual([topic for topic, _ in publications], [
            TOPIC + '/properties/report', TOPIC + '/commands/response/request_id=20250414-01',
        ])
        report, response = (payload for _, payload in publications)
        light, environment = report['services']
        self.assertEqual(light['service_id'], 'Light')
        self.assertIs(light['properties']['Power'], True)
        self.assertNotEqual(light['properties']['StateId'], old)
        self.assertEqual(light['properties']['StateId'],
                         self.device.report()['services'][0]['properties']['StateId'])
        self.assertEqual(environment, {'service_id': 'Environment', 'properties': {'Temperature': 23.5},
                                       'event_time': '20250414T010405Z'})
        self.assertEqual(response, {'result_code': 0})

    def test_incomplete_device_feedback_is_a_failed_command(self):
        self.device.set_light = self.writes.append
        publications = self.device.handle_command(
            TOPIC + '/commands/request_id=readback-mismatch', json.dumps(COMMAND).encode())
        self.assertEqual(self.writes, [True])
        self.assertIs(publications[0][1]['services'][0]['properties']['Power'], False)
        self.assertNotEqual(publications[1][1]['result_code'], 0)

    def test_late_mqtt_delivery_after_restart_preserves_the_later_command(self):
        from iotda_bench_device import BenchDevice

        first = TOPIC + '/commands/request_id=first'
        data = json.dumps(COMMAND).encode()
        self.device.handle_command(first, data)
        self.device.handle_command(TOPIC + '/commands/request_id=second',
                                   json.dumps({**COMMAND, 'paras': {'Power': False}}).encode())
        restarted = BenchDevice('bench_1', self.db, self.read_light, self.set_light, lambda: None)
        self.assertEqual(restarted.handle_command(first, data)[-1][1], {'result_code': 0})
        self.assertEqual(restarted.handle_command(first, json.dumps({**COMMAND, 'paras': {'Power': False}})
                                                 .encode())[-1][1]['result_code'], 1)
        self.assertEqual(self.writes, [True, False])
        self.assertFalse(self.lamp)

    def test_rejects_retained_other_device_and_non_boolean_parameters(self):
        topic = TOPIC + '/commands/request_id=example'
        data = json.dumps(COMMAND).encode()
        self.assertEqual(self.device.handle_command(topic, data, retained=True), [])
        self.assertEqual(self.device.handle_command(topic.replace('bench_1', 'other'), data), [])
        for value in ({**COMMAND, 'object_device_id': 'other'}, {**COMMAND, 'paras': {'Power': 1}}):
            replies = self.device.handle_command(topic, json.dumps(value).encode())
            self.assertEqual(replies, [(TOPIC + '/commands/response/request_id=example', {'result_code': 1})])
        self.assertEqual(self.writes, [])

    def test_temperature_requires_ds18b20_crc_and_numeric_millidegrees(self):
        from iotda_bench_device import read_ds18b20

        temperature = self.db.with_name('w1_slave')
        temperature.write_text('50 05 4b 46 7f ff 0c 10 1c : crc=1c YES\nvalues t=23562\n', encoding='utf8')
        self.assertEqual(read_ds18b20(temperature), 23.562)
        temperature.write_text('values : crc=1c NO\nvalues t=23562\n', encoding='utf8')
        with self.assertRaises(ValueError):
            read_ds18b20(temperature)

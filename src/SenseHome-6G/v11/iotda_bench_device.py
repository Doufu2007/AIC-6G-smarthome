"""Run the SenseHome light and temperature bench as a Huawei IoTDA MQTT device."""

import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import getpass
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import time
from uuid import uuid4


LOG = logging.getLogger(__name__)
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,128}')
MAX_COMMAND_BYTES = 4096


def mqtt_identity(device_id, secret, now):
    hour = now.astimezone(timezone.utc).strftime('%Y%m%d%H')
    password = hmac.new(hour.encode('ascii'), secret.encode('utf-8'), hashlib.sha256).hexdigest()
    return f'{device_id}_0_0_{hour}', device_id, password


def read_ds18b20(path):
    lines = path.read_text(encoding='ascii').splitlines()
    if len(lines) < 2 or not lines[0].endswith(' YES'):
        raise ValueError('DS18B20 CRC has not passed')
    matches = re.search(r'(?:^|\s)t=(-?\d+)\s*$', lines[1])
    if matches is None or not -55000 <= int(matches[1]) <= 125000:
        raise ValueError('DS18B20 temperature is invalid')
    return int(matches[1]) / 1000


class BenchDevice:
    """Drive a single GPIO lamp and derive telemetry from separate measurements."""

    def __init__(self, device_id, journal, read_light, set_light, read_temperature, *,
                 now=lambda: datetime.now(timezone.utc)):
        if not isinstance(device_id, str) or not IDENTIFIER.fullmatch(device_id):
            raise ValueError('Invalid IoTDA device ID')
        self.device_id = device_id
        self.topic = f'$oc/devices/{device_id}/sys'
        self.journal = journal
        self.read_light = read_light
        self.set_light = set_light
        self.read_temperature = read_temperature
        self.now = now
        self._last_power = None
        self._state_id = None
        with closing(sqlite3.connect(journal)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS iotda_commands (
                device_id TEXT NOT NULL, request_id TEXT NOT NULL,
                target INTEGER NOT NULL, result_code INTEGER,
                PRIMARY KEY (device_id, request_id)
            )''')

    def report(self):
        services = []
        try:
            power = self.read_light()
            if type(power) is not bool:
                raise ValueError('Invalid lamp feedback')
        except (OSError, ValueError) as error:
            LOG.warning('Skipping unreadable Light.Power measurement (%s)', type(error).__name__)
            self._last_power = None
        else:
            if power != self._last_power:
                self._last_power, self._state_id = power, uuid4().hex
            services.append({'service_id': 'Light', 'properties': {'Power': power, 'StateId': self._state_id}})
        try:
            temperature = self.read_temperature()
            if type(temperature) not in (int, float) or not math.isfinite(temperature):
                raise ValueError('Invalid temperature')
        except (OSError, ValueError) as error:
            LOG.warning('Skipping unreadable Environment.Temperature measurement (%s)', type(error).__name__)
        else:
            services.append({'service_id': 'Environment', 'properties': {'Temperature': temperature}})
        event_time = self.now().astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        return {'services': [dict(service, event_time=event_time) for service in services]}

    def _set_power(self, request_id, target):
        key = (self.device_id, request_id)
        with closing(sqlite3.connect(self.journal)) as db:
            with db:
                first_delivery = db.execute(
                    'INSERT OR IGNORE INTO iotda_commands VALUES (?, ?, ?, NULL)', (*key, target)).rowcount
                previous = db.execute('SELECT target, result_code FROM iotda_commands '
                                      'WHERE device_id=? AND request_id=?', key).fetchone()
            if not first_delivery:
                return previous[1] if previous[0] == target and previous[1] is not None else 1
            try:
                self.set_light(target)
                result = 0 if self.read_light() is target else 1
            except (OSError, ValueError) as error:
                LOG.warning('Lamp command could not be verified (%s)', type(error).__name__)
                result = 1
            with db:
                db.execute('UPDATE iotda_commands SET result_code=? WHERE device_id=? AND request_id=?',
                           (result, *key))
        return result

    def handle_command(self, topic, data, *, retained=False):
        request_id = topic.removeprefix(self.topic + '/commands/request_id=')
        if retained or request_id == topic or not IDENTIFIER.fullmatch(request_id):
            return []
        response = self.topic + '/commands/response/request_id=' + request_id
        try:
            if len(data) > MAX_COMMAND_BYTES:
                raise ValueError('Oversized MQTT command')
            message = json.loads(data)
            if not isinstance(message, dict) or message.get('object_device_id') not in (None, self.device_id):
                raise ValueError('Invalid direct-device command')
            parameters = message.get('paras')
            if (message.get('service_id') != 'Light' or message.get('command_name') != 'SetPower'
                    or not isinstance(parameters, dict) or set(parameters) != {'Power'}
                    or type(parameters['Power']) is not bool):
                raise ValueError('Invalid lamp command')
        except (ValueError, UnicodeError, RecursionError):
            return [(response, {'result_code': 1})]
        try:
            result = self._set_power(request_id, parameters['Power'])
        except sqlite3.Error as error:
            LOG.error('MQTT command journal unavailable (%s)', type(error).__name__)
            return [(response, {'result_code': 1})]
        return [*self._telemetry(), (response, {'result_code': result})]

    def _telemetry(self):
        report = self.report()
        return [(self.topic + '/properties/report', report)] if report['services'] else []


def run_mqtt(device, host, port, interval, *, secret=None, ca_file=None):
    import paho.mqtt.client as mqtt

    client_id, username, password = (mqtt_identity(device.device_id, secret, device.now())
                                     if secret is not None else (device.device_id, None, None))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)
    client.connect_timeout = 5
    client.max_queued_messages_set(32)
    subscription_ready = False
    if secret is not None:
        client.username_pw_set(username, password)
        tls = ssl.create_default_context(cafile=ca_file)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(tls)

    def publish(messages):
        for topic, payload in messages:
            info = client.publish(topic, json.dumps(payload, separators=(',', ':')), qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                LOG.warning('MQTT publication could not be queued (%s)', info.rc)

    def connected(connection, _userdata, _flags, reason, _properties):
        if reason.is_failure:
            LOG.error('MQTT authentication refused (%s)', reason)
        else:
            result, _ = connection.subscribe(device.topic + '/commands/#', qos=1)
            if result != mqtt.MQTT_ERR_SUCCESS:
                LOG.error('Cannot subscribe to IoTDA command topic (%s)', result)

    def subscribed(_connection, _userdata, _mid, reasons, _properties):
        nonlocal subscription_ready
        subscription_ready = bool(reasons) and not reasons[0].is_failure
        if subscription_ready:
            LOG.info('MQTT command subscription ready')
        else:
            LOG.error('IoTDA command subscription was refused')

    def incoming(_connection, _userdata, message):
        publish(device.handle_command(message.topic, message.payload, retained=message.retain))

    client.on_connect = connected
    client.on_subscribe = subscribed
    client.on_message = incoming
    retry_delay = 1
    try:
        while True:
            subscription_ready = False
            try:
                client.connect(host, port, keepalive=120)
                connected_deadline = time.monotonic() + 10
                next_report = 0
                while client.loop(timeout=0.2) == mqtt.MQTT_ERR_SUCCESS:
                    timestamp = time.monotonic()
                    if subscription_ready and timestamp >= next_report:
                        publish(device._telemetry())
                        next_report = timestamp + interval
                        retry_delay = 1
                    elif not subscription_ready and timestamp >= connected_deadline:
                        LOG.warning('Timed out waiting for the MQTT command subscription')
                        break
            except OSError as error:
                LOG.warning('MQTT connection unavailable (%s)', type(error).__name__)
            client.disconnect()
            LOG.info('Retrying MQTT connection in %s s', retry_delay)
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 30)
    except KeyboardInterrupt:
        client.disconnect()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, help='IoTDA MQTT device access hostname')
    parser.add_argument('--port', type=int, help='Default 8883, or 1883 for local simulation')
    parser.add_argument('--device-id', required=True)
    parser.add_argument('--journal', type=Path, required=True, help='Persistent SQLite file for this bench')
    parser.add_argument('--interval', type=float, default=2, help='Report interval in seconds')
    parser.add_argument('--ca-file', type=Path, help='Trusted CA bundle for the IoTDA device endpoint')
    parser.add_argument('--output-pin', type=int, help='BCM GPIO used to drive the test LED')
    parser.add_argument('--feedback-pin', type=int, help='BCM GPIO from an independent 3.3 V optical sensor')
    parser.add_argument('--feedback-active-low', action='store_true')
    parser.add_argument('--temperature-file', type=Path, help='DS18B20 w1_slave path')
    parser.add_argument('--simulate', action='store_true', help='Use synthetic measurements on a loopback broker')
    args = parser.parse_args(argv)
    port = args.port if args.port is not None else (1883 if args.simulate else 8883)
    if not 1 <= port <= 65535 or not 1 <= args.interval <= 15:
        parser.error('Set a valid port and a reporting interval between 1 and 15 seconds')
    if not IDENTIFIER.fullmatch(args.device_id):
        parser.error('Set a valid IoTDA device ID')
    if args.simulate and args.host not in ('127.0.0.1', '::1'):
        parser.error('Simulation requires an explicit loopback broker address')
    if not args.simulate and (args.output_pin is None or args.feedback_pin is None
                              or args.output_pin == args.feedback_pin or args.temperature_file is None):
        parser.error('A physical bench requires separate LED and optical sensor pins and a DS18B20 file')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    args.journal.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        secret = None
        if args.simulate:
            power = False

            def read_light():
                return power

            def set_light(value):
                nonlocal power
                power = value

            def read_temperature():
                return 23.5

            LOG.info('Bench mode: simulated measurements')
        else:
            secret = os.environ.get('SENSEHOME_IOTDA_DEVICE_SECRET')
            if not secret and sys.stdin.isatty():
                secret = getpass.getpass('IoTDA device secret: ')
            if not secret:
                parser.error('Set SENSEHOME_IOTDA_DEVICE_SECRET privately')
            if not args.temperature_file.is_file():
                parser.error('DS18B20 w1_slave file was not found')
            try:
                from gpiozero import DigitalInputDevice, DigitalOutputDevice
            except ImportError:
                parser.error('Physical bench requires gpiozero on Raspberry Pi OS')
            output = resources.enter_context(DigitalOutputDevice(args.output_pin, initial_value=False))
            feedback = resources.enter_context(DigitalInputDevice(args.feedback_pin, pull_up=args.feedback_active_low))

            def read_light():
                return bool(feedback.value)

            def set_light(value):
                output.value = int(value)
                time.sleep(0.1)

            def read_temperature():
                return read_ds18b20(args.temperature_file)

            LOG.info('Bench mode: GPIO output and independent optical/temperature measurements')
        device = BenchDevice(args.device_id, args.journal, read_light, set_light, read_temperature)
        try:
            run_mqtt(device, args.host, port, args.interval, secret=secret, ca_file=args.ca_file)
        except ImportError:
            parser.error('MQTT bench requires paho-mqtt 2.x')


if __name__ == '__main__':
    main()

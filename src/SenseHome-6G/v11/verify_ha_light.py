"""Verify the SenseHome dimming path against an explicitly selected HA light."""

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from ha_registry import HomeAssistantRegistry, websocket_url
from platform_execution import HAClient, HAError


class LightEvents:
    """Observe dispatches independently of the gateway and its receipt database."""

    def __init__(self, connection, token, entity):
        self.connection = connection
        self.entity = entity
        self.count = 0
        self.identifier = 1
        if self.receive().get('type') != 'auth_required':
            raise ValueError('Unexpected Home Assistant WebSocket greeting')
        connection.send(json.dumps({'type': 'auth', 'access_token': token}))
        hello = self.receive()
        if hello.get('type') != 'auth_ok':
            raise ValueError('Home Assistant WebSocket authentication failed')
        self.version = hello.get('ha_version')
        connection.send(json.dumps({'id': 1, 'type': 'subscribe_events', 'event_type': 'call_service'}))
        result = self.receive()
        if result.get('type') != 'result' or result.get('id') != 1 or result.get('success') is not True:
            raise ValueError('Home Assistant rejected call_service subscription')

    def receive(self, timeout=5):
        return json.loads(self.connection.recv(timeout=timeout))

    def dispatch_count(self):
        self.identifier += 1
        self.connection.send(json.dumps({'id': self.identifier, 'type': 'ping'}))
        deadline = time.monotonic() + 5
        while (remaining := deadline - time.monotonic()) > 0:
            message = self.receive(remaining)
            if message.get('type') == 'pong' and message.get('id') == self.identifier:
                return self.count
            if message.get('type') == 'event' and message.get('id') == 1:
                event = message['event']['data']
                targets = event['service_data'].get('entity_id', ())
                if isinstance(targets, str):
                    targets = (targets,)
                if (event['domain'] == 'light' and event['service'] == 'turn_on'
                        and isinstance(targets, (list, tuple)) and self.entity in targets):
                    self.count += 1
        raise TimeoutError('Home Assistant event synchronization timed out')


def light_state(state):
    return dict(state=state.get('state'), brightness=state.get('attributes', {}).get('brightness'),
                last_updated=state.get('last_updated'))


def brightness_matches(state, target):
    value = state['brightness']
    return state['state'] == 'on' and type(value) in (int, float) and abs(value - target * 255 / 100) <= 1


def lux_sample(read_state, sensor, now=None, max_age=30):
    """Reject stale, inferred, missing or non-lux results before actuation."""
    row = read_state(sensor)
    now = now or datetime.now(timezone.utc)
    meta = row.get('attributes', {})
    if (row.get('entity_id') != sensor or meta.get('unit_of_measurement') != 'lx'
            or meta.get('device_class') != 'illuminance' or meta.get('assumed_state')
            or type(row.get('state')) not in (int, float, str)):
        raise ValueError('A reporting illuminance sensor in lx is required')
    value = float(row['state'])
    stamp = datetime.fromisoformat(str(row.get('last_updated')).replace('Z', '+00:00'))
    if (stamp.tzinfo is None or not 0 <= (now - stamp).total_seconds() <= max_age
            or not math.isfinite(value) or value < 0):
        raise ValueError('Stale or invalid illuminance sample')
    return dict(lux=value, updated=stamp.isoformat())


def verify_light(gateway, read_state, dispatch_count, *, entity, text, target, preauthorized,
                 lux_sensor=None, min_delta=10., sensor_timeout=15.):
    """Exercise the same proposal and confirmation endpoints as the operator page."""
    catalog = gateway('devices')
    if catalog.get('mode') != 'home-assistant':
        raise ValueError('Select a running SenseHome instance in Home Assistant mode')
    device = next((item for item in catalog['devices'] if item['entity_id'] == entity), None)
    if not device or device.get('access') != 'control':
        raise ValueError('The selected lamp must already be authorized in the SenseHome inventory')

    before = light_state(read_state(entity))
    if before['state'] not in ('on', 'off') or brightness_matches(before, target):
        raise ValueError('Set the lamp to a different initial brightness in Home Assistant before testing')
    baseline = dispatch_count()
    card = gateway('proposals', {'text': text})
    expected = dict(entity_id=entity, service='light.turn_on', data={'brightness_pct': target})
    if card.get('status') != 'awaiting_confirmation' or card.get('actions') != [expected]:
        raise ValueError('The web proposal did not match exactly the selected lamp and brightness')
    pending = light_state(read_state(entity))
    if pending != before or dispatch_count() != baseline:
        raise ValueError('The lamp changed or Home Assistant saw a dispatch before authorization')

    if lux_sensor is not None:
        if (not re.fullmatch(r'sensor\.[a-z0-9_]+', lux_sensor)
                or not math.isfinite(min_delta) or min_delta <= 0 or not 0 < sensor_timeout <= 60):
            raise ValueError('Invalid lux verification parameters')
        previous = 0 if before['state']=='off' else before.get('brightness')
        if type(previous) not in (int,float) or not 0 <= previous <= 255:
            raise ValueError('Unknown initial brightness')
        direction = 1 if target*255/100 > previous else -1
        baseline_lux = lux_sample(read_state, lux_sensor)
        if light_state(read_state(entity)) != before or dispatch_count() != baseline:
            raise ValueError('State drift during illuminance check')
    nonce = secrets.token_hex(16)
    if preauthorized:
        endpoint = 'proposals'
        request = dict(text=text, request_id=nonce)
    else:
        endpoint = 'confirm'
        request = dict(proposal_id=card['proposal_id'], digest=card['digest'],
                       request_id=nonce, confirmed=True)
    started = datetime.now(timezone.utc)
    receipt = gateway(endpoint, request)
    steps = receipt.get('steps', [])
    if (receipt.get('status') != 'succeeded' or len(steps) != 1 or steps[0].get('status') != 'verified'
            or {key: steps[0].get(key) for key in expected} != expected
            or (preauthorized and receipt.get('auto_authorized') is not True)
            or not receipt.get('request_id')):
        raise ValueError('Execution did not return a verified receipt for the selected lamp')
    after = light_state(read_state(entity))
    count_after = dispatch_count()
    if not brightness_matches(after, target) or count_after != baseline + 1:
        raise ValueError('Independent brightness or HA dispatch count did not match')
    replay = gateway(endpoint, request)
    replay_state = light_state(read_state(entity))
    if (replay.get('duplicate') is not True or replay.get('request_id') != receipt['request_id']
            or dispatch_count() != count_after or replay_state != after):
        raise ValueError('Repeating the same request did not preserve the prior receipt and lamp state')
    observation = 'unrecorded'
    if lux_sensor is not None:
        stop = time.monotonic() + sensor_timeout
        observation = dict(sensor=lux_sensor, baseline=baseline_lux, minimum_lux_change=min_delta,
                           status='inconclusive', commanded_at=started.isoformat())
        while time.monotonic() < stop:
            sample = lux_sample(read_state, lux_sensor, max_age=90)
            observation['last'] = sample
            if (datetime.fromisoformat(sample['updated']) > started
                    and (sample['lux']-baseline_lux['lux'])*direction >= min_delta):
                if dispatch_count() == count_after and light_state(read_state(entity)) == after:
                    observation['status'] = 'correlated_lux_change'
                break
            time.sleep(.25)
    return {
        'physical_observation': observation,
        'schema': 'sensehome.ha_light_acceptance.v1', 'observed_at': datetime.now(timezone.utc).isoformat(),
        'entity_id': entity, 'room': device.get('room'), 'text': text, 'target_pct': target,
        'before': before, 'before_authorization': pending, 'independent_ha_readback': after,
        'request_id': receipt['request_id'], 'status': receipt['status'],
        'authorization': 'preauthorized' if preauthorized else 'explicit_cli_operator',
        'ha_dispatches': count_after - baseline, 'replay_duplicate': replay['duplicate'],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway', default='http://127.0.0.1:8765')
    parser.add_argument('--ha-url', default=os.environ.get('SENSEHOME_HA_URL'))
    parser.add_argument('--entity', required=True)
    parser.add_argument('--text', default='把书房灯调到四成')
    parser.add_argument('--target', default=40, type=int, choices=range(1, 101), metavar='1..100')
    parser.add_argument('--preauthorized', action='store_true')
    parser.add_argument('--virtual', action='store_true', help='Mark the HA entity as a virtual test fixture')
    parser.add_argument('--lux-sensor', help='Separate measured illuminance entity, e.g. sensor.study_lux')
    parser.add_argument('--min-lux-delta', type=float, default=10.)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    ha_token = os.environ.get('SENSEHOME_HA_TOKEN')
    operator_key = os.environ.get('SENSEHOME_OPERATOR_KEY')
    if not args.ha_url or not ha_token or not operator_key:
        parser.error('Set SENSEHOME_HA_URL, SENSEHOME_HA_TOKEN and SENSEHOME_OPERATOR_KEY')
    gateway_url = urlsplit(args.gateway)
    if (gateway_url.scheme != 'http' or gateway_url.hostname not in ('127.0.0.1', 'localhost')
            or gateway_url.username or gateway_url.password or gateway_url.query or gateway_url.fragment
            or gateway_url.path not in ('', '/')):
        parser.error('Use the loopback HTTP address of SenseHome')
    if not re.fullmatch(r'light\.[a-z0-9_]+', args.entity):
        parser.error('--entity requires one Home Assistant light entity ID')
    if args.output.exists():
        parser.error('Choose a new acceptance report path')

    opener = build_opener(ProxyHandler({}))
    headers = {'Authorization': 'Bearer ' + operator_key, 'X-SenseHome-Session': secrets.token_hex(16),
               'Content-Type': 'application/json'}

    def gateway(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(args.gateway.rstrip('/') + '/api/v1/' + path, data=data, headers=headers)
        with opener.open(request, timeout=45) as response:
            return json.load(response)

    try:
        connect = HomeAssistantRegistry.require_dependency()
        from websockets.exceptions import WebSocketException
    except ImportError:
        parser.error('Install websockets >= 15, < 17')
    try:
        client = HAClient(args.ha_url, ha_token)
        with connect(websocket_url(args.ha_url), proxy=None, open_timeout=5, close_timeout=1) as connection:
            events = LightEvents(connection, ha_token, args.entity)
            result = verify_light(gateway, client.get_state, events.dispatch_count, entity=args.entity,
                                  text=args.text, target=args.target, preauthorized=args.preauthorized,
                                  lux_sensor=args.lux_sensor, min_delta=args.min_lux_delta)
            result.update(ha_version=events.version, virtual_fixture=args.virtual)
        # Exclusive creation preserves the results of a previous onsite run.
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write('\n')
    except ValueError as exc:
        parser.exit(1, f'验收失败。{exc}\n')
    except (HAError, OSError, WebSocketException) as exc:
        parser.exit(1, f'验收失败。{type(exc).__name__}\n')
    print(json.dumps(result, ensure_ascii=False))
    if args.lux_sensor and result['physical_observation']['status'] != 'correlated_lux_change':
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Read-only Home Assistant registry and event cache; device writes remain REST."""

import copy
from datetime import datetime
import json
import threading
import time
from urllib.parse import urlsplit, urlunsplit


_REGISTRIES = ('config/area_registry/list', 'config/device_registry/list',
               'config/entity_registry/list')
_UPDATES = ('area_registry_updated', 'device_registry_updated', 'entity_registry_updated')


def websocket_url(base_url):
    parsed = urlsplit(base_url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('invalid Home Assistant registry URL')
    scheme = 'wss' if parsed.scheme == 'https' else 'ws'
    return urlunsplit((scheme, parsed.netloc, parsed.path.rstrip('/') + '/api/websocket', '', ''))


def _records(rows, key):
    if not isinstance(rows, list):
        raise ValueError('invalid Home Assistant registry response')
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key] or row[key] in result:
            raise ValueError('invalid Home Assistant registry record')
        result[row[key]] = row
    return result


def _aliases(row):
    values = row.get('aliases', [])
    return [value for value in values if isinstance(value, str) and value.strip()] if isinstance(values, list) else []


class HomeAssistantRegistry:
    @staticmethod
    def require_dependency():
        from websockets.sync.client import connect

        return connect

    def __init__(self, base_url, token):
        self.url = websocket_url(base_url)
        self._token = token
        self._lock = threading.Lock()
        self._revision = 0
        self._fresh = False
        self._entities = {}
        self._states = {}
        self._areas = {}
        self._devices = {}
        self._request_id = 0
        self.on_state_change = None

    def snapshot(self):
        with self._lock:
            return {'revision': self._revision, 'fresh': self._fresh,
                    'entities': copy.deepcopy(self._entities), 'states': copy.deepcopy(self._states)}

    def inventory_snapshot(self):
        with self._lock:
            if not self._fresh:
                raise RuntimeError('Home Assistant inventory is stale')
            return copy.deepcopy(dict(areas=self._areas, devices=self._devices,
                                      entities=self._entities, states=self._states))

    @staticmethod
    def _message(connection, timeout=5):
        value = json.loads(connection.recv(timeout=timeout))
        if not isinstance(value, dict):
            raise ValueError('invalid Home Assistant WebSocket message')
        return value

    def _request(self, connection, events, command, **data):
        self._request_id += 1
        request_id = self._request_id
        connection.send(json.dumps(dict(id=request_id, type=command, **data)))
        deadline = time.monotonic() + 5
        while True:
            response = self._message(connection, timeout=max(0, deadline - time.monotonic()))
            if response.get('type') == 'event':
                if len(events) >= 500:
                    raise RuntimeError('excess Home Assistant events during registry refresh')
                events.append(response)
            elif response.get('type') == 'result' and response.get('id') == request_id:
                if response.get('success') is not True:
                    raise RuntimeError('Home Assistant rejected registry command: ' + command)
                return response.get('result')
            if time.monotonic() >= deadline:
                raise TimeoutError('Home Assistant registry command timed out')

    def load(self, connection):
        if self._message(connection).get('type') != 'auth_required':
            raise RuntimeError('Home Assistant WebSocket did not request authentication')
        connection.send(json.dumps({'type': 'auth', 'access_token': self._token}))
        if self._message(connection).get('type') != 'auth_ok':
            raise RuntimeError('Home Assistant WebSocket authentication failed')
        events = []
        for event_type in ('state_changed', *_UPDATES):
            self._request(connection, events, 'subscribe_events', event_type=event_type)
        areas = _records(self._request(connection, events, _REGISTRIES[0]), 'area_id')
        devices = _records(self._request(connection, events, _REGISTRIES[1]), 'id')
        rows = _records(self._request(connection, events, _REGISTRIES[2]), 'entity_id')
        states = _records(self._request(connection, events, 'get_states'), 'entity_id')
        entities = {}
        for entity_id, row in rows.items():
            device_id = row.get('device_id')
            device = devices.get(device_id, {})
            area_id = row.get('area_id') or device.get('area_id')
            area = areas.get(area_id, {})
            entities[entity_id] = {
                'area_id': area_id, 'device_id': device_id, 'room': area.get('name'),
                'name': row.get('name'),
                'room_aliases': _aliases(area), 'aliases': _aliases(row) + _aliases(device),
                'disabled': bool(row.get('disabled_by') or device.get('disabled_by')),
            }
        with self._lock:
            self._entities, self._states = entities, states
            self._areas = {key: {'name': row.get('name')} for key, row in areas.items()}
            self._devices = {key: {field: row.get(field) for field in
                                    ('area_id', 'name', 'name_by_user', 'manufacturer', 'model', 'disabled_by')}
                             for key, row in devices.items()}
            self._revision += 1
            self._fresh = True
        for event in events:
            self.handle_event(event, notify=False)

    @staticmethod
    def update_time(state):
        raw = state.get('last_updated')
        try:
            parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
            return parsed.timestamp() if parsed.utcoffset() is not None else None
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            return None

    def handle_event(self, message, *, notify=True):
        event = message.get('event')
        if not isinstance(event, dict):
            return
        kind = event.get('event_type')
        transition = None
        with self._lock:
            if kind in _UPDATES:
                self._fresh = False
                return
            if kind != 'state_changed' or not self._fresh:
                return
            data = event.get('data')
            if not isinstance(data, dict) or not isinstance(data.get('entity_id'), str):
                return
            entity_id, state = data['entity_id'], data.get('new_state')
            current = self._states.get(entity_id)
            old = data.get('old_state')
            if isinstance(state, dict) and state.get('entity_id') == entity_id:
                stamp = self.update_time(state)
                latest = self.update_time(current) if current is not None else None
                if current is not None and stamp is not None and latest is not None and stamp <= latest:
                    return
                if current is not None and (stamp is None or latest is None):
                    if state.get('last_updated', '') <= current.get('last_updated', ''):
                        return
                self._states[entity_id] = state
                if (notify and self.on_state_change is not None and current is not None
                        and stamp is not None and latest is not None and isinstance(old, dict)
                        and old.get('entity_id') == entity_id and self.update_time(old) == latest
                        and old.get('state') == current.get('state')
                        and state.get('state') != current.get('state')
                        and not self._entities.get(entity_id, {}).get('disabled', False)):
                    transition = (copy.deepcopy(current), copy.deepcopy(state))
            elif state is None and isinstance(old, dict) and current is not None:
                if current.get('last_updated') == old.get('last_updated'):
                    self._states.pop(entity_id, None)
        if transition is not None:
            self.on_state_change(*transition)

    def run(self, stop, on_snapshot, on_error):
        from websockets.exceptions import WebSocketException
        connect = self.require_dependency()

        while not stop.is_set():
            try:
                with connect(self.url, proxy=None, open_timeout=3, close_timeout=1,
                             max_size=8 * 1024 * 1024) as connection:
                    self.load(connection)
                    on_snapshot()
                    while not stop.is_set() and self.snapshot_is_fresh():
                        try:
                            self.handle_event(self._message(connection, timeout=1))
                        except TimeoutError:
                            continue
            except (OSError, TypeError, ValueError, RuntimeError, WebSocketException) as exc:
                on_error(type(exc).__name__)
            finally:
                with self._lock:
                    self._fresh = False
                on_snapshot()
            stop.wait(2)

    def snapshot_is_fresh(self):
        with self._lock:
            return self._fresh

    def control_allowed(self, entity_id):
        with self._lock:
            if (self._fresh and entity_id in self._states and
                    not self._entities.get(entity_id, {}).get('disabled', False)):
                return self._revision
            return None

"""Project household inventory onto the data allowed in the AgentArts tools."""

import copy
import threading
import time
import unicodedata

from capabilities import DEVICE_SERVICES


DISCOVERABLE_DOMAINS = DEVICE_SERVICES.keys() | {
    'binary_sensor', 'sensor', 'camera', 'event', 'lock', 'vacuum', 'water_heater',
    'air_quality', 'alarm_control_panel', 'lawn_mower', 'valve', 'weather',
}
_STATE_ATTRIBUTES = {'unit_of_measurement', 'device_class', 'brightness', 'current_position',
                     'current_temperature', 'temperature', 'temperature_unit', 'min_temp', 'max_temp',
                     'target_temp_step', 'percentage', 'percentage_step', 'humidity', 'current_humidity',
                     'min_humidity', 'max_humidity', 'air_quality_index', 'particulate_matter_0_1',
                     'particulate_matter_2_5', 'particulate_matter_10', 'carbon_dioxide'}
_ROOM_SYNONYMS = (
    ('卫生间', '厕所', '洗手间', '浴室', '盥洗室'),
    ('客厅', '起居室'),
    ('门口', '玄关', '门厅', '入户'),
    ('卧室', '卧房'),
)
DEVICE_NAMES = {'灯': 'light', '灯光': 'light', '照明': 'light', '窗帘': 'cover', '帘子': 'cover', '布帘': 'cover', '遮光帘': 'cover',
                '插座': 'switch', '开关': 'switch', '插排': 'switch', '插口': 'switch', '空调': 'climate', '风扇': 'fan', '排风扇': 'fan',
                '排气扇': 'fan'}
DEVICE_CLASS_NAMES = {
    ('humidifier', 'humidifier'): '加湿器', ('humidifier', 'dehumidifier'): '除湿机',
    ('media_player', 'tv'): '电视', ('media_player', 'speaker'): '音箱', ('media_player', 'receiver'): '功放',
}


def _clean_name(value):
    return unicodedata.normalize('NFKC', value).strip().casefold()


def _names(*values):
    names = {}
    for value in values:
        if isinstance(value, str) and value.strip():
            names.setdefault(_clean_name(value), value.strip())
    return list(names.values())


def _list(value):
    return value if isinstance(value, (list, tuple)) else []


def room_names(entry):
    room = entry.get('room')
    names = _names(room, *_list(entry.get('room_aliases')))
    if isinstance(room, str):
        label = _clean_name(room)
        for synonyms in _ROOM_SYNONYMS:
            if label in synonyms:
                return _names(*names, *synonyms)
    return names


def room_matches(entry, name):
    return isinstance(name, str) and _clean_name(name) in {_clean_name(value) for value in room_names(entry)}


def entity_metadata(entity, state, *, rooms=None, registered=None):
    """Combine an approved local override with an HA registry entry and REST data."""
    registered = registered or {}
    attrs = state.get('attributes', {})
    override = (rooms or {}).get(entity, {})
    if isinstance(override, str):
        override = {'room': override}
    if not isinstance(override, dict):
        raise ValueError('entity override must be a room string or object')
    room = override.get('room') or registered.get('room') or state.get('room') or attrs.get('room') or '未分组'
    if not isinstance(room, str) or not room.strip():
        room = '未分组'
    # An explicit reassignment must not retain a synonym from the old area.
    has_room_override = bool(override.get('room'))
    old_area_aliases = [] if has_room_override else _list(registered.get('room_aliases'))
    saved_aliases = _list(state.get('room_aliases')) if state.get('room') == room else []
    device_class = attrs.get('device_class')
    class_name = DEVICE_CLASS_NAMES.get((entity.partition('.')[0], device_class)) if isinstance(device_class, str) else None
    result = {
        'room': room,
        'room_aliases': _names(*_list(override.get('room_aliases')), *old_area_aliases, *saved_aliases),
        'name': override.get('name') or registered.get('name') or state.get('name') or attrs.get('friendly_name') or entity,
        'aliases': _names(*_list(override.get('aliases')), *_list(registered.get('aliases')),
                          *_list(state.get('aliases')), class_name),
    }
    if not isinstance(result['name'], str) or not result['name'].strip():
        result['name'] = entity
    if entity.partition('.')[0] in ('sensor', 'binary_sensor') and isinstance(device_class, str):
        result['device_class'] = device_class
    result['room_aliases'] = [name for name in room_names(result) if _clean_name(name) != _clean_name(room)]
    for key in ('area_id', 'device_id'):
        value = override.get(key)
        if not value and (key != 'area_id' or not has_room_override):
            value = registered.get(key) or state.get(key)
        if isinstance(value, str) and value:
            result[key] = value
    return result


def demo_household(catalog, states):
    catalog, states = copy.deepcopy((catalog, states))
    known = {entry['entity_id'] for entry in catalog}
    climate_attributes = dict(temperature=23, current_temperature=24, min_temp=16, max_temp=30,
                              target_temp_step=0.5, temperature_unit='°C', supported_features=1)
    for entity, room, name, state, attributes in (
        ('light.patio', '阳台', '阳台灯', 'off', {}),
        ('light.bedroom', '卧室', '卧室灯', 'off', {}),
        ('light.kitchen', '厨房', '厨房灯', 'off', {}),
        ('light.bathroom', '卫生间', '卫生间灯', 'off', {}),
        ('light.entry', '门口', '门口灯', 'off', {}),
        ('switch.patio', '阳台', '阳台插座', 'off', {}),
        ('climate.living', '客厅', '客厅空调', 'cool', climate_attributes),
    ):
        if entity not in known:
            catalog.append(dict(entity_id=entity, kind=entity.partition('.')[0], room=room, name=name,
                                aliases=[], available=True))
            states[entity] = dict(state=state, attributes=attributes, last_updated='initial')
    for entry in catalog:
        alias = {'light.living': '起居室的顶灯', 'cover.study': '阅读区的窗帘',
                 'light.kitchen': '灶台那边的灯'}.get(entry['entity_id'])
        if alias:
            entry['aliases'] = _names(*entry.get('aliases', ()), alias)
        entry['room_aliases'] = [name for name in room_names(entry)
                                 if isinstance(entry.get('room'), str) and _clean_name(name) != _clean_name(entry['room'])]
    extras = {
        'binary_sensor.front_door': dict(kind='binary_sensor', room='门口', name='入户门磁',
                                         aliases=['大门门磁'], state='off',
                                         attributes={'device_class': 'door'}),
        'camera.front_door': dict(kind='camera', room='门口', name='门口监控',
                                  aliases=['门口摄像头'], state='online', attributes={}),
        'sensor.living_temperature': dict(kind='sensor', room='客厅', name='客厅温度', aliases=[],
                                          state='24', attributes={'unit_of_measurement': '°C', 'device_class': 'temperature'}),
    }
    return catalog, states, {entity: dict(value, entity_id=entity, last_updated='initial')
                              for entity, value in extras.items()}


class DeviceInventory:
    def __init__(self, controller, *, ha_client=None, rooms=None, extra_states=None, registry=None):
        self.controller = controller
        self.ha_client = ha_client
        self.rooms = copy.deepcopy(rooms or {})
        self.registry = registry
        self.extra_states = copy.deepcopy(extra_states or {})
        self._lock = threading.RLock()

    def set_extra_state(self, entity_id, state, last_updated):
        with self._lock:
            if entity_id not in self.extra_states:
                raise KeyError(entity_id)
            self.extra_states[entity_id]['state'] = state
            self.extra_states[entity_id]['last_updated'] = last_updated
            return copy.deepcopy(self.extra_states[entity_id])

    def _entries(self):
        registry = self.registry.snapshot() if self.registry is not None else None
        if registry and registry['fresh']:
            states = list(registry['states'].values())
        else:
            states = self.ha_client.get_states() if self.ha_client is not None else []
        registered_entities = registry['entities'] if registry else {}
        state_index = {state['entity_id']: state for state in states}
        supported_services = getattr(self.controller.client, 'supported_services', None)
        live_services = supported_services(states) if self.ha_client is not None and callable(supported_services) else {}
        entries = {}
        for row in self.controller.catalog:
            entity = row['entity_id']
            registered = registered_entities.get(entity, {})
            if registered.get('disabled'):
                continue
            metadata = entity_metadata(entity, row, rooms=self.rooms, registered=registered)
            services = row.get('supported_services', row.get('capabilities', {}).get('supported_services'))
            if services is None:
                services = DEVICE_SERVICES.get(row['kind'], ())
            if entity in live_services:
                services = [service for service in services if service in live_services[entity]]
            available = row.get('available') is True
            if self.ha_client is not None:
                available = available and state_index.get(entity, {}).get('state', 'unavailable') not in (
                    'unknown', 'unavailable')
            entries[entity] = dict(entity_id=entity, kind=row['kind'], **metadata,
                                   available=available, access='control' if services else 'read_only',
                                   supported_services=list(services),
                                   source=self.controller.mode if self.ha_client is None else 'home-assistant')
        with self._lock:
            extras_snapshot = [copy.deepcopy(v) for v in self.extra_states.values()]
            extra_keys = set(self.extra_states)
        for value in [*states, *extras_snapshot]:
            entity = value.get('entity_id', '')
            kind = entity.partition('.')[0]
            registered = registered_entities.get(entity, {})
            if entity in entries or kind not in DISCOVERABLE_DOMAINS or registered.get('disabled'):
                continue
            metadata = entity_metadata(entity, value, rooms=self.rooms, registered=registered)
            entries[entity] = dict(entity_id=entity, kind=kind, **metadata,
                                   available=value.get('state', 'unavailable') not in ('unknown', 'unavailable'),
                                   access='event_only' if kind in ('camera', 'event') else 'read_only',
                                   supported_services=[], source='software-demo' if entity in extra_keys
                                   else 'home-assistant')
        return entries

    def list_devices(self, room=None):
        if room is not None and (not isinstance(room, str) or not room.strip()):
            raise ValueError('room must be a nonempty string')
        return [entry for entry in self._entries().values() if room is None or room_matches(entry, room)]

    def get_device_state(self, entity_id):
        entry = self._entries()[entity_id]
        if any(row['entity_id'] == entity_id for row in self.controller.catalog):
            value = self.controller.snapshot([entity_id])[entity_id]
        else:
            with self._lock:
                extra_val = copy.deepcopy(self.extra_states.get(entity_id))
            value = extra_val if extra_val is not None else self.ha_client.get_state(entity_id)
        state = value.get('state', 'unavailable')
        attributes = {}
        if entry['kind'] == 'camera':
            state = state if state in ('unknown', 'unavailable') else 'online'
        else:
            attributes = {key: item for key, item in value.get('attributes', {}).items()
                          if key in _STATE_ATTRIBUTES and type(item) in (str, int, float, bool)}
        result = dict(entity_id=entity_id, state=state, attributes=attributes,
                      source=entry['source'], last_updated=value.get('last_updated'),
                      observed_at=value.get('observed_at', time.time()))
        if value.get('read_error_type'):
            result['read_error_type'] = value['read_error_type']
        return result

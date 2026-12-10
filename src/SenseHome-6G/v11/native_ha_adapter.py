"""Native Home Assistant REST adapter for the SenseHome control inventory.

Discovery reads HA states only. State verification is platform state evidence,
not proof that a physical actuator moved. Missing optional capabilities are
treated conservatively instead of inventing features.
"""
import copy
import re
import time

from capabilities import (DEVICE_SERVICES, MEDIA_POWER_FEATURES, PERCENT_TARGETS, POWER_SERVICES,
                          media_power_supported, percent_control_available, percent_target_supported,
                          position_data_valid, position_valid,
                          temperature_control_available, temperature_target_supported)
from inventory import entity_metadata
from platform_execution import HAError, NotDispatched


def _kind_of(entity):
    if isinstance(entity, str) and re.fullmatch(r'[a-z_]+\.[a-z0-9_]+', entity):
        kind = entity.partition('.')[0]
        if kind in DEVICE_SERVICES:
            return kind
    return None


class NativeHAAdapter:
    def __init__(self, client, *, rooms=None, registry=None):
        self.client = client
        self.rooms = dict(rooms or {})
        self.registry = registry
        self.published_revision = None
        self.control_allowlist = None
        self.catalog_services = None

    @staticmethod
    def _kind(entity_id):
        kind = _kind_of(entity_id)
        if kind is None:
            raise NotDispatched('unsupported native entity')
        return kind

    def _temperature_unit(self, timeout=None):
        getter = getattr(self.client, 'get_config', None)
        if not callable(getter) or (timeout is not None and timeout <= 0):
            return None
        try:
            config = getter(timeout=timeout)
        except (HAError, OSError):
            return None
        units = config.get('unit_system') if isinstance(config, dict) else None
        return units.get('temperature') if isinstance(units, dict) else None

    def _normalize(self, value, *, temperature_unit=None):
        if not isinstance(value, dict) or not isinstance(value.get('entity_id'), str):
            raise HAError('invalid_native_state')
        kind = self._kind(value['entity_id'])
        if not isinstance(value.get('state'), str) or not isinstance(value.get('attributes', {}), dict):
            raise HAError('invalid_native_state')
        state = copy.deepcopy(value)
        attrs = state.setdefault('attributes', {})
        # HA templates can serialize integer percentages as floats. Keep
        # action validation exact and normalize only integral observations.
        percent_attribute = {'cover': 'current_position', 'fan': 'percentage'}.get(kind)
        percent = attrs.get(percent_attribute)
        if type(percent) is float and 0 <= percent <= 100 and percent.is_integer():
            attrs[percent_attribute] = int(percent)
        services = []
        brightness = False
        if kind in ('light', 'switch'):
            services = list(DEVICE_SERVICES[kind])
        elif kind in ('fan', 'humidifier') and state['state'] in ('on', 'off'):
            services = list(POWER_SERVICES[kind])
            target_service = DEVICE_SERVICES[kind][-1]
            if percent_control_available(target_service, state):
                services.append(target_service)
        elif kind == 'media_player':
            services = [service for service in MEDIA_POWER_FEATURES if media_power_supported(service, state)]
        if kind == 'light':
            modes = attrs.get('supported_color_modes', [])
            brightness = isinstance(modes, list) and any(
                m in {'brightness', 'color_temp', 'hs', 'xy', 'rgb', 'rgbw', 'rgbww', 'white'} for m in modes)
        elif kind == 'cover':
            features = attrs.get('supported_features')
            if type(features) is int and features >= 0:
                if features & 1: services.append('cover.open_cover')
                if features & 2: services.append('cover.close_cover')
                if features & 4 and position_valid(attrs.get('current_position')):
                    services.append('cover.set_cover_position')
        elif kind == 'climate':
            attrs['temperature_unit'] = temperature_unit
            if temperature_control_available(state):
                services = list(DEVICE_SERVICES[kind])
        if state['state'] in ('unavailable', 'unknown'):
            services = []
        if self.registry is not None:
            attrs['catalog_revision'] = self.registry.control_allowed(value['entity_id'])
        if not self.control_allowed(value['entity_id']):
            services = []
        if self.catalog_services is not None:
            ceiling = self.catalog_services.get(value['entity_id'], ())
            services = [service for service in services if service in ceiling]
        attrs['supported_services'] = services
        attrs['brightness_supported'] = brightness
        attrs['platform_adapter'] = 'native-ha-rest'
        return state

    def supported_services(self, states):
        """Evaluate live capabilities for an already-read group of native states."""
        unit = self._temperature_unit() if any(_kind_of(state.get('entity_id')) == 'climate' for state in states) else None
        return {state['entity_id']: self._normalize(state, temperature_unit=unit)['attributes']['supported_services']
                for state in states if _kind_of(state.get('entity_id')) is not None}

    def configured_for_control(self, entity_id):
        if self.control_allowlist is not None and entity_id not in self.control_allowlist:
            return False
        override = self.rooms.get(entity_id)
        return not isinstance(override, dict) or override.get('access', 'control') == 'control'

    def publish_catalog(self, catalog, revision):
        self.catalog_services = {row['entity_id']: frozenset(row['capabilities']['supported_services']) for row in catalog}
        self.published_revision = revision

    def control_allowed(self, entity_id):
        if not self.configured_for_control(entity_id):
            return False
        if self.registry is None:
            return True
        revision = self.registry.control_allowed(entity_id)
        return revision is not None and revision == self.published_revision

    def get_state(self, entity_id):
        kind = self._kind(entity_id)
        state = self.client.get_state(entity_id)
        if state.get('entity_id') != entity_id:
            raise HAError('native_entity_mismatch')
        unit = self._temperature_unit() if kind == 'climate' else None
        return self._normalize(state, temperature_unit=unit)

    def get_state_with_timeout(self, entity_id, timeout):
        kind = self._kind(entity_id)
        deadline = time.monotonic() + timeout
        bounded_read = getattr(self.client, 'get_state_with_timeout', None)
        state = (bounded_read(entity_id, timeout) if callable(bounded_read)
                 else self.client.get_state(entity_id))
        if state.get('entity_id') != entity_id:
            raise HAError('native_entity_mismatch')
        unit = self._temperature_unit(deadline - time.monotonic()) if kind == 'climate' else None
        return self._normalize(state, temperature_unit=unit)

    def validate_action(self, entity_id, service, data, state=None):
        if state is None:
            state = self.get_state(entity_id)
        else:
            unit = state.get('attributes', {}).get('temperature_unit')
            revision = state.get('attributes', {}).get('catalog_revision')
            if self.registry is not None and revision != self.published_revision:
                raise NotDispatched('native_registry_revision_changed')
            state = self._normalize(state, temperature_unit=unit)
        if state.get('entity_id') != entity_id or service not in state['attributes']['supported_services']:
            raise NotDispatched('unsupported_native_service')
        if not isinstance(data, dict):
            raise NotDispatched('invalid_native_service_data')
        if service == 'light.turn_on':
            if set(data) - {'brightness_pct'}:
                raise NotDispatched('invalid_native_light_data')
            if 'brightness_pct' in data:
                value = data['brightness_pct']
                if type(value) is not int or not 0 <= value <= 100:
                    raise NotDispatched('invalid_native_brightness')
                if not state['attributes']['brightness_supported']:
                    raise NotDispatched('native_brightness_unsupported')
        elif service == 'climate.set_temperature':
            if not temperature_target_supported(data, state):
                raise NotDispatched('invalid_native_target_temperature')
        elif service == 'cover.set_cover_position':
            if not position_data_valid(data):
                raise NotDispatched('invalid_native_target_position')
        elif service in PERCENT_TARGETS:
            if not percent_target_supported(service, data, state):
                raise NotDispatched('unsupported_native_target_percentage')
        elif data:
            raise NotDispatched('native_service_requires_empty_data')

    def call_service(self, entity_id, service, data):
        self.validate_action(entity_id, service, data)
        return self.client.call_service(entity_id, service, copy.deepcopy(data))

    def call_service_checked(self, entity_id, service, data, *, state, authorization_expires_at, now):
        """ExecutionStore already GET-checked state; do not add another GET.

        Re-reading inside the transport could outlive the consent deadline.
        This method validates the owned snapshot and checks time at send.
        """
        self.validate_action(entity_id, service, data, state=state)
        if authorization_expires_at is not None and now() >= authorization_expires_at:
            raise NotDispatched('authorization_expired_before_send')
        return self.client.call_service(entity_id, service, copy.deepcopy(data))

    def discover_catalog(self, *, registry_snapshot=None):
        if registry_snapshot and registry_snapshot['fresh']:
            states = list(registry_snapshot['states'].values())
        else:
            states = self.client.get_states()
        if not isinstance(states, list):
            raise HAError('invalid_native_state_list')
        catalog, seen = [], set()
        registered = registry_snapshot['entities'] if registry_snapshot else {}
        for value in states:
            if not isinstance(value, dict):
                raise HAError('invalid_native_state_list')
            entity = value.get('entity_id')
            kind = _kind_of(entity)
            if kind is None or registered.get(entity, {}).get('disabled'):
                continue
            if entity in seen:
                raise HAError('duplicate_native_entity')
            seen.add(entity)
            state = self._normalize(value)
            attrs = state['attributes']
            services = (list(DEVICE_SERVICES[kind]) if kind == 'climate' or self.registry is not None
                        else attrs['supported_services'])
            if not self.configured_for_control(entity):
                services = []
            metadata = entity_metadata(entity, value, rooms=self.rooms, registered=registered.get(entity))
            catalog.append(dict(entity_id=entity, kind=kind, **metadata,
                available=self.registry is not None or state['state'] not in ('unavailable', 'unknown'),
                capabilities=dict(supported_services=services,
                                  brightness_supported=attrs['brightness_supported'])))
        return catalog

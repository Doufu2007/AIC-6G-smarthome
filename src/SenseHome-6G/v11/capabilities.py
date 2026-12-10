"""Runtime capability checks shared by proposal and platform boundaries.

Missing declarations preserve legacy SDK compatibility. Native and software
adapters provide explicit declarations; false and empty are restrictive.
"""

import math


POWER_SERVICES = {
    domain: (f'{domain}.turn_on', f'{domain}.turn_off')
    for domain in ('light', 'switch', 'fan', 'humidifier', 'media_player')
}
PERCENT_TARGETS = {'fan.set_percentage': 'percentage', 'humidifier.set_humidity': 'humidity'}
MEDIA_ON = {'on', 'idle', 'playing', 'paused', 'buffering'}
MEDIA_POWER_FEATURES = {'media_player.turn_on': 128, 'media_player.turn_off': 256}

DEVICE_SERVICES = {
    **POWER_SERVICES,
    'cover': ('cover.open_cover', 'cover.close_cover', 'cover.set_cover_position'),
    'fan': (*POWER_SERVICES['fan'], 'fan.set_percentage'),
    'humidifier': (*POWER_SERVICES['humidifier'], 'humidifier.set_humidity'),
    'climate': ('climate.set_temperature',),
}


def _finite(value):
    return type(value) in (int, float) and -math.inf < value < math.inf


def position_valid(value):
    return type(value) is int and 0 <= value <= 100


def position_data_valid(data):
    return isinstance(data, dict) and set(data) == {'position'} and position_valid(data['position'])


def percent_data_valid(service, data):
    key = PERCENT_TARGETS[service]
    return (isinstance(data, dict) and set(data) == {key} and position_valid(data[key])
            and (service != 'fan.set_percentage' or data[key] > 0))


def percent_control_available(service, state):
    if state.get('state') not in ('on', 'off'):
        return False
    attrs = state.get('attributes', {})
    if service == 'fan.set_percentage':
        features, step = attrs.get('supported_features'), attrs.get('percentage_step')
        return (type(features) is int and features >= 0 and bool(features & 1)
                and position_valid(attrs.get('percentage'))
                and (step is None or (_finite(step) and 1 <= step <= 100)))
    values = [attrs.get(key) for key in ('min_humidity', 'humidity', 'max_humidity')]
    return all(_finite(value) for value in values) and 0 <= values[0] <= values[1] <= values[2] <= 100


def percent_target_supported(service, data, state):
    if not percent_data_valid(service, data) or not percent_control_available(service, state):
        return False
    attrs = state['attributes']
    target = data[PERCENT_TARGETS[service]]
    if service == 'humidifier.set_humidity':
        return attrs['min_humidity'] <= target <= attrs['max_humidity']
    step = attrs.get('percentage_step')
    # HA presents discrete steps as integer percentages, e.g. 33, 66, 100.
    return step is None or target == 100 or target == math.floor(round(target / step) * step + 1e-7)


def media_power_supported(service, state):
    features = state.get('attributes', {}).get('supported_features')
    return (state.get('state') in MEDIA_ON | {'off', 'standby'}
            and type(features) is int and features >= 0
            and bool(features & MEDIA_POWER_FEATURES[service]))


def temperature_data_valid(data):
    return isinstance(data, dict) and set(data) == {'temperature'} and _finite(data['temperature'])


def temperature_control_available(state):
    attrs = state.get('attributes', {})
    features = attrs.get('supported_features')
    low, high = attrs.get('min_temp'), attrs.get('max_temp')
    return (state.get('state') in ('cool', 'heat') and attrs.get('temperature_unit') == '°C' and
            type(features) is int and features >= 0 and bool(features & 1) and
            all(_finite(x) for x in (attrs.get('temperature'), low, high)) and low <= high)


def temperature_target_supported(data, state):
    if not temperature_data_valid(data) or not temperature_control_available(state):
        return False
    attrs = state['attributes']
    target = data['temperature']
    low, high = attrs['min_temp'], attrs['max_temp']
    if not low <= target <= high:
        return False
    step = attrs.get('target_temp_step')
    if step is None:
        return True
    if not _finite(step) or step <= 0:
        return False
    steps = (target - low) / step
    return math.isfinite(steps) and abs(steps - round(steps)) <= 1e-7


def validate_actions(actions, catalog, states):
    """Raise ValueError for a missing, unavailable, or unsupported target."""
    if not isinstance(states, dict):
        raise ValueError('runtime states required')
    index = {entry['entity_id']: entry for entry in catalog}
    for action in actions:
        entity = action['entity_id']
        entry = index.get(entity)
        if entry is None or entry.get('available') is not True:
            raise ValueError('entity unavailable')
        state = states.get(entity)
        if not isinstance(state, dict) or not isinstance(state.get('state'), str):
            raise ValueError('entity state unavailable')
        if not state['state'] or state['state'].lower() in ('unknown', 'unavailable') or state.get('read_error_type'):
            raise ValueError('entity state unavailable')
        if 'entity_id' in state and state['entity_id'] != entity:
            raise ValueError('entity state identity mismatch')
        attrs = state.get('attributes', {})
        if not isinstance(attrs, dict):
            raise ValueError('invalid entity attributes')
        for declaration in (entry, attrs):
            services = declaration.get('supported_services')
            if services is not None:
                if not isinstance(services, (list, tuple)) or not all(isinstance(x, str) for x in services):
                    raise ValueError('invalid supported services')
                if action['service'] not in services:
                    raise ValueError('unsupported entity service')
        if 'brightness_pct' in action['data']:
            if any(declaration.get('brightness_supported') is False for declaration in (entry, attrs)):
                raise ValueError('entity does not support brightness')
            modes = attrs.get('supported_color_modes')
            if modes is not None:
                if not isinstance(modes, (list, tuple)) or not all(isinstance(x, str) for x in modes):
                    raise ValueError('invalid supported color modes')
                if not set(modes) - {'onoff', 'unknown'}:
                    raise ValueError('entity does not support brightness')
        if action['service'] == 'climate.set_temperature' and not temperature_target_supported(action['data'], state):
            raise ValueError('unsupported target temperature or climate mode')
        if action['service'] == 'cover.set_cover_position' and (
                not position_data_valid(action['data']) or not position_valid(attrs.get('current_position'))):
            raise ValueError('unsupported or unreadable cover position')
        service = action['service']
        if service in PERCENT_TARGETS and not percent_target_supported(service, action['data'], state):
            raise ValueError('unsupported target percentage or unreadable appliance state')
        if service in (*POWER_SERVICES['fan'], *POWER_SERVICES['humidifier']) and state['state'] not in ('on', 'off'):
            raise ValueError('unknown appliance power state')
        if service in MEDIA_POWER_FEATURES and not media_power_supported(service, state):
            raise ValueError('unsupported media power operation')

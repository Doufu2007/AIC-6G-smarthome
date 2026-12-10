"""Read a Home Assistant inventory for room-by-room onsite acceptance."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from ha_registry import HomeAssistantRegistry
from inventory import DISCOVERABLE_DOMAINS, entity_metadata
from native_ha_adapter import NativeHAAdapter
from platform_execution import HAClient, HAError


def coverage(snapshot, adapter, allowed):
    areas = snapshot['areas']
    devices = snapshot['devices']
    registered = snapshot['entities']
    states = snapshot['states']
    supported = adapter.supported_services(list(states.values()))
    entities = []
    for key in sorted(registered.keys() | states.keys()):
        record = registered.get(key, {})
        live = states.get(key)
        metadata = entity_metadata(key, live or {}, registered=record)
        domain = key.partition('.')[0]
        services = supported.get(key, [])
        if record.get('disabled'):
            access = 'disabled'
        elif live is None:
            access = 'no_state'
        elif live.get('state') in (None, 'unknown', 'unavailable'):
            access = 'unavailable'
        elif services:
            access = 'control_allowed' if key in allowed else 'control_not_approved'
        elif domain not in DISCOVERABLE_DOMAINS:
            access = 'discovered_only'
        else:
            access = 'state_only'
        entities.append(dict(entity_id=key, domain=domain, area_id=metadata.get('area_id'),
                             room=metadata['room'], device_id=metadata.get('device_id'),
                             name=metadata['name'], access=access, supported_services=services,
                             enabled_services=services if access == 'control_allowed' else [],
                             physical_verification='pending'))
    return dict(
        schema='sensehome.ha_site_inventory.v1', observed_at=datetime.now(timezone.utc).isoformat(),
        source='home_assistant_registry', operation='read_only',
        areas=[dict(area_id=key, name=value.get('name'),
                    entities=sum(row['area_id'] == key for row in entities),
                    devices=sum(row.get('area_id') == key for row in devices.values()))
               for key, value in sorted(areas.items())],
        devices=[dict(device_id=key, area_id=value.get('area_id'),
                      name=value.get('name_by_user') or value.get('name'),
                      manufacturer=value.get('manufacturer'), model=value.get('model'),
                      disabled=bool(value.get('disabled_by')),
                      entities=[row['entity_id'] for row in entities if row['device_id'] == key],
                      physical_verification='pending')
                 for key, value in sorted(devices.items())],
        unassigned_entities=sum(row['area_id'] not in areas for row in entities),
        entities=entities,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ha-url', default=os.environ.get('SENSEHOME_HA_URL'))
    parser.add_argument('--registry-config', type=Path, help='Read the same ha_registry.json used by web_demo.py')
    parser.add_argument('--output', type=Path, required=True, help='Private local JSON destination')
    args = parser.parse_args(argv)
    token = os.environ.get('SENSEHOME_HA_TOKEN')
    if not args.ha_url or not token:
        parser.error('set SENSEHOME_HA_URL and SENSEHOME_HA_TOKEN')
    try:
        allowed = []
        if args.registry_config:
            config = json.loads(args.registry_config.read_text(encoding='utf-8-sig'))
            if not isinstance(config, dict) or set(config) - {'control_entities'}:
                raise ValueError()
            allowed = config.get('control_entities', [])
            if not isinstance(allowed, list) or any(not isinstance(value, str) for value in allowed):
                raise ValueError()
    except (ValueError, OSError):
        parser.error('could not read a valid ha_registry.json')
    try:
        from websockets.exceptions import WebSocketException
        connect = HomeAssistantRegistry.require_dependency()
    except ImportError:
        parser.error('install websockets >= 15, < 17')
    try:
        registry = HomeAssistantRegistry(args.ha_url, token)
        with connect(registry.url, proxy=None, open_timeout=3, close_timeout=1,
                     max_size=8 * 1024 * 1024) as connection:
            registry.load(connection)
            snapshot = registry.inventory_snapshot()
        report = coverage(snapshot, NativeHAAdapter(HAClient(args.ha_url, token)), frozenset(allowed))
    except (HAError, OSError, ValueError, RuntimeError, WebSocketException) as error:
        parser.error('Home Assistant inventory unavailable (' + type(error).__name__ + ')')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: len(report[key]) for key in ('areas', 'devices', 'entities')}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

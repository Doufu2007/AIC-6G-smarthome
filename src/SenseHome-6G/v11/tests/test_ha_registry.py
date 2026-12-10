import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from audit_home import coverage
from ha_registry import HomeAssistantRegistry
from native_ha_adapter import NativeHAAdapter
from platform_execution import NotDispatched
from web_demo import DemoApp


AREAS = [{'area_id': 'area-office', 'name': '书房', 'aliases': ['办公间']},
         {'area_id': 'area-bath', 'name': '卫生间', 'aliases': ['盥洗间']}]
DEVICES = [{'id': 'device-fan', 'area_id': 'area-office'}]
ENTITIES = [{'entity_id': 'fan.hall', 'device_id': 'device-fan', 'area_id': 'area-bath',
             'aliases': ['排气扇'], 'name': '顶置排风', 'disabled_by': None},
            {'entity_id': 'fan.secondary', 'device_id': 'device-fan', 'disabled_by': 'user'}]
FAN_STATE = {'entity_id': 'fan.hall', 'state': 'off', 'last_updated': 'v1', 'attributes': {}}


class Socket:
    def __init__(self):
        self.messages = [{'type': 'auth_required'}, {'type': 'auth_ok'}]

    def send(self, message):
        action = json.loads(message)
        if action['type'] == 'auth':
            return
        result = {'config/area_registry/list': AREAS, 'config/device_registry/list': DEVICES,
                  'config/entity_registry/list': ENTITIES, 'get_states': [FAN_STATE],
                  'subscribe_events': None}[action['type']]
        self.messages.append(dict(type='result', id=action['id'], success=True, result=result))

    def recv(self, *, timeout):
        return json.dumps(self.messages.pop(0))


class RegistryTests(unittest.TestCase):
    def test_site_inventory_includes_empty_rooms_and_disabled_entities(self):
        registry = HomeAssistantRegistry('http://homeassistant.local:8123', 'private')
        registry.load(Socket())
        report = coverage(registry.inventory_snapshot(), NativeHAAdapter(object()), frozenset())
        self.assertEqual(report['operation'], 'read_only')
        self.assertEqual({row['name'] for row in report['areas']}, {'书房', '卫生间'})
        self.assertEqual(report['devices'][0]['physical_verification'], 'pending')
        entities = {row['entity_id']: row for row in report['entities']}
        self.assertEqual(entities['fan.hall']['room'], '卫生间')
        self.assertEqual(entities['fan.hall']['access'], 'control_not_approved')
        self.assertEqual(entities['fan.hall']['enabled_services'], [])
        self.assertEqual(entities['fan.secondary']['access'], 'disabled')
        registry.handle_event({'event': {'event_type': 'area_registry_updated'}})
        with self.assertRaises(RuntimeError):
            registry.inventory_snapshot()

    def test_initial_snapshot_and_state_events_are_versioned(self):
        registry = HomeAssistantRegistry('http://homeassistent.local:8123', 'private')
        socket = Socket()
        registry.load(socket)
        snapshot = registry.snapshot()
        self.assertEqual(snapshot['entities']['fan.hall']['room'], '卫生间')
        self.assertEqual(snapshot['entities']['fan.hall']['device_id'], 'device-fan')
        self.assertEqual(snapshot['entities']['fan.hall']['room_aliases'], ['盥洗间'])
        self.assertEqual(snapshot['entities']['fan.hall']['aliases'], ['排气扇'])
        self.assertTrue(snapshot['entities']['fan.secondary']['disabled'])
        self.assertEqual(snapshot['states']['fan.hall']['state'], 'off')

        registry.handle_event({'type': 'event', 'event': {
            'event_type': 'state_changed', 'data': {'entity_id': 'fan.hall',
                                                    'new_state': {**FAN_STATE, 'state': 'on', 'last_updated': 'v2'}}}})
        updated = registry.snapshot()
        self.assertEqual(updated['states']['fan.hall']['state'], 'on')
        self.assertEqual(updated['revision'], snapshot['revision'])
        registry.handle_event({'type': 'event', 'event': {'event_type': 'area_registry_updated'}})
        self.assertFalse(registry.snapshot()['fresh'])

    def test_registry_updates_invalidate_old_native_control_even_after_reconnect(self):
        registry = HomeAssistantRegistry('http://homeassistant.local:8123', 'private')
        registry.load(Socket())

        class REST:
            def get_state(self, entity):
                return FAN_STATE

            def call_service(self, *args):
                self.writes = args

        client = REST()
        adapter = NativeHAAdapter(client, registry=registry)
        adapter.published_revision = registry.snapshot()['revision']
        before = adapter.get_state('fan.hall')
        self.assertIn('fan.turn_on', before['attributes']['supported_services'])
        registry.load(Socket())
        adapter.published_revision = registry.snapshot()['revision']
        with self.assertRaises(NotDispatched):
            adapter.call_service_checked('fan.hall', 'fan.turn_on', {}, state=before,
                                         authorization_expires_at=None, now=lambda: 0)
        self.assertFalse(hasattr(client, 'writes'))

    def test_web_registry_is_opt_in_and_only_approved_fan_can_control(self):
        class REST:
            def __init__(self, url, token):
                pass

            def get_states(self):
                return [FAN_STATE]

            def get_state(self, entity):
                return FAN_STATE

        with TemporaryDirectory() as home, patch('web_demo.HAClient', REST), patch.object(
                HomeAssistantRegistry, 'require_dependency'):
            config = Path(home) / 'ha_registry.json'
            config.write_text('{"control_entities": ["fan.hall"]}', encoding='utf8')
            app = DemoApp(home, 'operator-secret', 'tool-secret',
                          ha_url='http://homeassistant.local:8123', ha_token='private')
            self.assertEqual(app.inventory.list_devices()[0]['access'], 'read_only')
            app.ha_registry.load(Socket())
            app.refresh_home_catalog()
            entity, = app.inventory.list_devices(room='厕所')
            self.assertEqual(entity['access'], 'control')
            self.assertEqual(entity['area_id'], 'area-bath')
            self.assertEqual(entity['aliases'], ['排气扇'])
            app.ha_registry.handle_event({'event': {'event_type': 'entity_registry_updated'}})
            self.assertEqual(app.inventory.list_devices()[0]['access'], 'read_only')

"""Native adapter tests with official REST-shaped responses, no real platform."""
import copy
import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class NativeAdapterTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / 'native_ha_adapter.py'
        self.assertTrue(source.exists(), 'native HA adapter is not implemented')
        self.module = importlib.import_module('native_ha_adapter')
        class Client:
            def __init__(inner):
                inner.calls = []
                inner.states = {
                    'light.desk': dict(entity_id='light.desk', state='off', last_updated='v0',
                        attributes=dict(friendly_name='台灯', room='书房', supported_color_modes=['brightness'])),
                    'cover.study': dict(entity_id='cover.study', state='closed', last_updated='v0',
                        attributes=dict(friendly_name='窗帘', room='书房', supported_features=3)),
                    'light.simple': dict(entity_id='light.simple', state='off', last_updated='v0',
                        attributes=dict(supported_color_modes=['onoff'])),
                }
            def get_state(inner, entity): return copy.deepcopy(inner.states[entity])
            def get_states(inner): return copy.deepcopy(list(inner.states.values()))
            def call_service(inner, entity, service, data):
                inner.calls.append((entity, service, data))
                return []
        self.client = Client()
        self.adapter = self.module.NativeHAAdapter(self.client)

    def test_light_brightness_and_cover_capabilities_are_discovered(self):
        self.assertTrue(self.adapter.get_state('light.desk')['attributes']['brightness_supported'])
        self.assertFalse(self.adapter.get_state('light.simple')['attributes']['brightness_supported'])
        self.assertEqual(self.adapter.get_state('cover.study')['attributes']['supported_services'],
                         ['cover.open_cover', 'cover.close_cover'])

    def test_supported_actions_forward_exact_entity_and_data(self):
        self.adapter.call_service('light.desk', 'light.turn_on', {'brightness_pct': 40})
        self.adapter.call_service('cover.study', 'cover.close_cover', {})
        self.assertEqual(self.client.calls, [('light.desk', 'light.turn_on', {'brightness_pct': 40}),
                                             ('cover.study', 'cover.close_cover', {})])

    def test_cover_position_requires_feature_and_readable_position(self):
        device = self.client.states['cover.study']
        device['attributes']['supported_features'] = 7
        with self.assertRaises(self.module.NotDispatched):
            self.adapter.call_service('cover.study', 'cover.set_cover_position', {'position': 45})
        device['attributes']['current_position'] = 0.0
        for value in (True, -1, 101, 45.1, 45.0):
            with self.assertRaises(self.module.NotDispatched):
                self.adapter.call_service('cover.study', 'cover.set_cover_position', {'position': value})
        self.assertEqual(self.client.calls, [])
        self.adapter.call_service('cover.study', 'cover.set_cover_position', {'position': 45})
        self.assertEqual(self.client.calls, [('cover.study', 'cover.set_cover_position', {'position': 45})])

    def test_fan_requires_a_fresh_on_off_state_and_forwards_switch_only(self):
        self.client.states['fan.extractor'] = dict(
            entity_id='fan.extractor', state='off', last_updated='fan-0', attributes={})
        self.adapter.call_service('fan.extractor', 'fan.turn_on', {})
        with self.assertRaises(self.module.NotDispatched):
            self.adapter.call_service('fan.extractor', 'fan.turn_on', {'percentage': 50})
        self.assertEqual(self.client.calls, [('fan.extractor', 'fan.turn_on', {})])

    def test_home_controls_require_confirmation_and_verify_parameter_readback(self):
        from controller import Controller

        for entity, name, state, attrs, command, service, key, value in (
            ('fan.living', '风扇', 'on', {'supported_features': 1, 'percentage': 20.0},
             '把客厅风扇风速调到50%', 'fan.set_percentage', 'percentage', 50),
            ('cover.living', '窗帘', 'closed', {'supported_features': 7, 'current_position': 0.0},
             '把客厅窗帘开度调到45%', 'cover.set_cover_position', 'position', 45),
            ('humidifier.living', '加湿器', 'off',
             {'min_humidity': 30, 'max_humidity': 70, 'humidity': 45},
             '把客厅加湿器湿度调到55%', 'humidifier.set_humidity', 'humidity', 55),
            ('media_player.living', '电视', 'off', {'supported_features': 384},
             '打开客厅电视', 'media_player.turn_on', None, 'idle'),
        ):
            self.client.states[entity] = dict(
                entity_id=entity, state=state, last_updated='before',
                attributes=dict(friendly_name=name, room='客厅', **attrs))

            def dispatch(target, action, data):
                self.client.calls.append((target, action, data))
                device = self.client.states[target]
                if key is None:
                    device['state'] = value
                elif key == 'position':
                    device['state'] = 'open'
                    device['attributes']['current_position'] = float(value)
                elif key == 'percentage':
                    device['attributes'][key] = float(value)
                else:
                    device['attributes'][key] = value
                device['last_updated'] = 'after'
                return []

            self.client.call_service = dispatch
            with self.subTest(entity=entity), TemporaryDirectory() as folder:
                controller = Controller(folder, self.adapter.discover_catalog(), self.adapter)
                card = controller.propose(command)
                self.assertEqual(card['status'], 'awaiting_confirmation', card)
                data = {key: value} if key else {}
                self.assertEqual(card['payload']['actions'], [dict(entity_id=entity, service=service, data=data)])
                self.assertEqual(self.client.calls, [])
                confirmation = dict(proposal_id=card['proposal_id'], digest=card['digest'],
                                    request_id='new-appliance', confirmed=True)
                self.assertEqual(controller.confirm(confirmation)['status'], 'succeeded')
                self.assertTrue(controller.confirm(confirmation)['duplicate'])
                self.assertEqual(self.client.calls, [(entity, service, data)])
                self.client.calls.clear()

    def test_new_native_controls_fail_closed_when_feedback_or_capability_is_missing(self):
        from platform_execution import NotDispatched

        cases = (
            ('fan.extractor', 'on', {'supported_features': 1}, 'fan.set_percentage', {'percentage': 50}),
            ('fan.extractor', 'on', {'supported_features': 1, 'percentage': 25, 'percentage_step': 25},
             'fan.set_percentage', {'percentage': 27}),
            ('humidifier.room', 'on', {'min_humidity': 40, 'max_humidity': 60, 'humidity': 45},
             'humidifier.set_humidity', {'humidity': 75}),
            ('media_player.tv', 'off', {'supported_features': 128}, 'media_player.turn_off', {}),
        )
        for entity, state, attrs, service, data in cases:
            with self.subTest(service=service, data=data):
                self.client.states[entity] = dict(entity_id=entity, state=state, last_updated='before', attributes=attrs)
                with self.assertRaises(NotDispatched):
                    self.adapter.call_service(entity, service, data)
        self.assertEqual(self.client.calls, [])

    def test_unmapped_appliance_and_hazard_status_is_visible_without_control(self):
        from controller import Controller
        from inventory import DeviceInventory

        inputs = (
            ('valve.water', '厨房', 'closed', {'device_class': 'water'}),
            ('sensor.fine_dust', '客厅', '12', {'device_class': 'pm25', 'unit_of_measurement': 'µg/m³'}),
            ('binary_sensor.leak', '厕所', 'off', {'device_class': 'moisture'}),
            ('lawn_mower.garden', '庭院', 'docked', {}),
        )
        for entity, room, state, attrs in inputs:
            self.client.states[entity] = dict(entity_id=entity, state=state, last_updated='before',
                                              attributes=dict(room=room, **attrs))
        with TemporaryDirectory() as folder:
            controller = Controller(folder, self.adapter.discover_catalog(), self.adapter)
            inventory = DeviceInventory(controller, ha_client=self.client)
            for entity, room, state, attrs in inputs:
                with self.subTest(entity=entity):
                    entry = next((row for row in inventory.list_devices(room) if row['entity_id'] == entity), None)
                    self.assertIsNotNone(entry)
                    self.assertEqual(entry['access'], 'read_only')
                    self.assertEqual(inventory.get_device_state(entity)['state'], state)
                    self.assertEqual(inventory.get_device_state(entity)['attributes'], attrs)
        self.assertEqual(self.client.calls, [])

    def test_supported_media_alias_does_not_redirect_to_a_different_device_class(self):
        from controller import Controller

        self.client.states['media_player.living'] = dict(
            entity_id='media_player.living', state='off', last_updated='before',
            attributes=dict(friendly_name='家庭扬声器', room='客厅', supported_features=128, device_class='speaker'))
        with TemporaryDirectory() as folder:
            controller = Controller(folder, self.adapter.discover_catalog(), self.adapter)
            self.assertEqual(controller.propose('打开客厅电视')['status'], 'clarification')
            self.assertEqual(controller.propose('打开客厅音箱')['status'], 'awaiting_confirmation')
        self.assertEqual(self.client.calls, [])

    def test_missing_cover_features_and_onoff_brightness_reject_without_post(self):
        self.client.states['cover.study']['attributes'].pop('supported_features')
        self.assertEqual(self.adapter.get_state('cover.study')['attributes']['supported_services'], [])
        for entity, service, data in [('cover.study', 'cover.open_cover', {}),
                                      ('light.simple', 'light.turn_on', {'brightness_pct': 50})]:
            with self.assertRaises(self.module.NotDispatched):
                self.adapter.call_service(entity, service, data)
        self.assertEqual(self.client.calls, [])

    def test_discovery_reads_catalog_without_service_calls(self):
        catalog = self.adapter.discover_catalog()
        self.assertEqual({e['entity_id'] for e in catalog}, set(self.client.states))
        desk = next(e for e in catalog if e['entity_id'] == 'light.desk')
        self.assertEqual((desk['name'], desk['room'], desk['kind']), ('台灯', '书房', 'light'))
        self.assertEqual(self.client.calls, [])

    def test_checked_send_has_no_hidden_state_get_that_can_outlive_consent(self):
        state = self.adapter.get_state('light.desk')
        def forbidden_read(entity): raise AssertionError('unexpected second network state read')
        self.client.get_state = forbidden_read
        self.adapter.call_service_checked('light.desk', 'light.turn_on', {}, state=state,
                                           authorization_expires_at=102, now=lambda: 100)
        self.assertEqual(self.client.calls, [('light.desk', 'light.turn_on', {})])

    def test_checked_send_rejects_expired_original_consent(self):
        state = self.adapter.get_state('light.desk')
        with self.assertRaises(self.module.NotDispatched):
            self.adapter.call_service_checked('light.desk', 'light.turn_on', {}, state=state,
                                               authorization_expires_at=102, now=lambda: 102)
        self.assertEqual(self.client.calls, [])


if __name__ == '__main__': unittest.main(verbosity=2)

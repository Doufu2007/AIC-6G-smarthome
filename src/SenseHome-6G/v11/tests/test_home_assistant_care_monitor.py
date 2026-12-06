from contextlib import closing
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from care import CareStore
from home_assistant_care_monitor import HomeAssistantCareMonitor


class StateReader:
    def __init__(self):
        self.states = {
            'binary_sensor.bedroom_sos': {
                'entity_id': 'binary_sensor.bedroom_sos', 'state': 'off',
                'last_updated': '2026-11-26T10:00:00+00:00',
                'last_changed': '2026-11-26T10:00:00+00:00', 'attributes': {},
            },
        }
        self.lock = threading.Lock()

    def get_state(self, entity_id):
        with self.lock:
            return dict(self.states[entity_id])

    def set_state(self, state, updated):
        with self.lock:
            self.states['binary_sensor.bedroom_sos'].update(
                state=state, last_updated=updated, last_changed=updated)


class HomeAssistantCareMonitorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.reader = StateReader()
        self.care = CareStore(Path(self.directory.name) / 'care.sqlite')
        self.config = {'binary_sensor.bedroom_sos': {'area_id': 'bedroom'}}
        self.monitor = HomeAssistantCareMonitor(
            Path(self.directory.name) / 'monitor.sqlite', self.care, self.reader, self.config)

    def test_active_sensor_creates_one_deduplicated_incident_with_source(self):
        first = self.monitor.poll_once()
        self.assertEqual(first, [])
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        incidents = self.monitor.poll_once()
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]['area_id'], 'bedroom')
        self.assertEqual(incidents[0]['source'], 'home_assistant')
        self.assertEqual(incidents[0]['source_entity_id'], 'binary_sensor.bedroom_sos')
        self.assertEqual(incidents[0]['notifications'][0]['channel'], 'demo_inbox')
        self.assertEqual(self.monitor.poll_once(), [])
        self.assertEqual(len(self.care.list_incidents()), 1)

    def test_active_sensor_on_first_start_is_not_silently_missed(self):
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        incidents = self.monitor.poll_once()
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]['status'], 'pending_ack')

    def test_released_and_retriggered_sensor_creates_a_new_incident(self):
        self.monitor.poll_once()
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        self.monitor.poll_once()
        self.reader.set_state('off', '2026-11-26T10:02:00+00:00')
        self.monitor.poll_once()
        self.reader.set_state('on', '2026-11-26T10:03:00+00:00')
        self.assertEqual(len(self.monitor.poll_once()), 1)
        self.assertEqual(len(self.care.list_incidents()), 2)

    def test_restart_does_not_replay_a_still_active_sensor(self):
        self.monitor.poll_once()
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        original = self.monitor.poll_once()[0]
        restarted = HomeAssistantCareMonitor(
            Path(self.directory.name) / 'monitor.sqlite', self.care, self.reader, self.config)
        self.assertEqual(restarted.poll_once(), [])
        self.assertEqual(len(self.care.list_incidents()), 1)
        self.assertEqual(self.care.get_incident(original['id'])['source_entity_id'],
                         'binary_sensor.bedroom_sos')

    def test_invalid_or_actuator_entity_cannot_be_configured_as_care_input(self):
        for config in (
            {'light.bedroom': {'area_id': 'bedroom'}},
            {'binary_sensor.bad id': {'area_id': 'bedroom'}},
            {'binary_sensor.bedroom_sos': {'area_id': ''}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                HomeAssistantCareMonitor(Path(self.directory.name) / 'invalid.sqlite', self.care,
                                         self.reader, config)

    def test_unavailable_read_does_not_create_incident_and_can_recover(self):
        self.monitor.poll_once()
        self.reader.set_state('unavailable', '2026-11-26T10:01:00+00:00')
        self.assertEqual(self.monitor.poll_once(), [])
        self.reader.set_state('on', '2026-11-26T10:02:00+00:00')
        self.assertEqual(len(self.monitor.poll_once()), 1)

    def test_transition_that_happened_while_monitor_was_offline_is_not_missed(self):
        self.monitor.poll_once()
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        self.assertEqual(len(self.monitor.poll_once()), 1)
        self.reader.set_state('on', '2026-11-26T10:03:00+00:00')
        incidents = self.monitor.poll_once()
        self.assertEqual(len(incidents), 1)
        self.assertEqual(len(self.care.list_incidents()), 2)

    def test_active_state_must_match_home_assistant_binary_state(self):
        with self.assertRaises(ValueError):
            HomeAssistantCareMonitor(
                Path(self.directory.name) / 'wrong-state.sqlite', self.care, self.reader,
                {'binary_sensor.bedroom_sos': {'area_id': 'bedroom', 'active_state': 'On'}})

    def test_monitor_reports_sensor_read_health(self):
        self.assertEqual(self.monitor.health()[0]['status'], 'not_polled')
        self.monitor.poll_once()
        successful = self.monitor.health()[0]
        self.assertEqual(successful['status'], 'ok')
        self.reader.set_state('unavailable', '2026-11-26T10:02:00+00:00')
        self.monitor.poll_once()
        self.assertEqual(self.monitor.health()[0]['status'], 'unavailable')
        with patch.object(self.reader, 'get_state', side_effect=TimeoutError):
            self.monitor.poll_once()
        failed = self.monitor.health()[0]
        self.assertEqual(failed['status'], 'error')
        self.assertEqual(failed['last_success_at'], successful['last_success_at'])

    def test_invalid_state_or_timestamp_keeps_last_confirmed_activation(self):
        entity_id = 'binary_sensor.bedroom_sos'
        activated = '2026-11-26T10:01:00+00:00'
        self.reader.set_state('on', activated)
        self.assertEqual(len(self.monitor.poll_once()), 1)
        for value in ('unavailable', 'invalid', ['off']):
            self.reader.set_state(value, '2026-11-26T10:02:00+00:00')
            self.assertEqual(self.monitor.poll_once(), [])
            self.assertEqual(self.monitor.health()[0]['status'], 'unavailable')
        self.reader.states[entity_id].update(
            state='on', last_updated='2026-11-26T10:02:00+00:00', last_changed='bad timestamp')
        self.assertEqual(self.monitor.poll_once(), [])
        self.assertEqual(self.monitor.health()[0]['status'], 'unavailable')
        self.reader.states[entity_id]['last_changed'] = activated
        self.assertEqual(self.monitor.poll_once(), [])
        self.assertEqual(len(self.care.list_incidents()), 1)

    def test_legacy_active_cursor_reconciles_attribute_updates_without_replay(self):
        legacy_path = Path(self.directory.name) / 'legacy.sqlite'
        entity_id = 'binary_sensor.bedroom_sos'
        with closing(sqlite3.connect(legacy_path)) as db, db:
            db.execute('''CREATE TABLE care_sensor_cursor (
                       entity_id TEXT PRIMARY KEY, area_id TEXT NOT NULL, active_state TEXT NOT NULL,
                       last_state TEXT NOT NULL, last_updated TEXT NOT NULL, initialized_at REAL NOT NULL)''')
            db.execute('INSERT INTO care_sensor_cursor VALUES (?, ?, ?, ?, ?, ?)',
                       (entity_id, 'bedroom', 'on', 'on', '2026-11-26T10:02:00+00:00', 0))
        self.reader.states[entity_id].update(
            state='on', last_updated='2026-11-26T10:03:00+00:00', last_changed='2026-11-26T10:01:00+00:00')
        monitor = HomeAssistantCareMonitor(legacy_path, self.care, self.reader, self.config)
        self.assertEqual(monitor.poll_once(), [])
        with closing(sqlite3.connect(legacy_path)) as db:
            self.assertEqual(db.execute('SELECT last_changed FROM care_sensor_cursor').fetchone()[0],
                             '2026-11-26T10:01:00+00:00')
        self.reader.set_state('on', '2026-11-26T10:04:00+00:00')
        self.assertEqual(len(monitor.poll_once()), 1)

    def test_stale_snapshot_cannot_replay_an_older_alarm(self):
        self.reader.set_state('off', '2026-11-26T10:02:00+00:00')
        self.monitor.poll_once()
        self.reader.set_state('on', '2026-11-26T10:01:00+00:00')
        self.assertEqual(self.monitor.poll_once(), [])
        self.assertEqual(self.monitor.health()[0]['status'], 'unavailable')
        self.reader.set_state('on', '2026-11-26T10:03:00+00:00')
        self.assertEqual(len(self.monitor.poll_once()), 1)


if __name__ == '__main__':
    unittest.main()

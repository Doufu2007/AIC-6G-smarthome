"""Convert configured Home Assistant SOS sensor transitions into incidents."""

from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import re
import sqlite3
import threading
import time
from pathlib import Path

from platform_execution import HAError


_SOS_ENTITY = re.compile(r'(binary_sensor|input_boolean)\.[a-z0-9_]+\Z')


class HomeAssistantCareMonitor:
    def __init__(self, db_path, care_store, state_reader, sources, *, now=time.time):
        if not isinstance(sources, dict):
            raise ValueError('SOS sensor sources must be an object')
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.care_store = care_store
        self.state_reader = state_reader
        self.now = now
        self.sources = {}
        self.poll_health = {}
        self.health_lock = threading.Lock()
        for entity_id, config in sources.items():
            if not isinstance(entity_id, str) or not _SOS_ENTITY.fullmatch(entity_id):
                raise ValueError('SOS sources must be binary_sensor or input_boolean entities')
            if isinstance(config, str):
                area_id, active_state = config, 'on'
            elif isinstance(config, dict):
                area_id, active_state = config.get('area_id'), config.get('active_state', 'on')
            else:
                raise ValueError('invalid SOS source configuration')
            if (not isinstance(area_id, str) or not 0 < len(area_id.strip()) <= 80
                    or not area_id.strip().isprintable()):
                raise ValueError('SOS source requires a valid area ID')
            if active_state not in ('on', 'off'):
                raise ValueError('SOS active state must match Home Assistant on/off values')
            self.sources[entity_id] = dict(area_id=area_id.strip(), active_state=active_state)
            self.poll_health[entity_id] = dict(entity_id=entity_id, area_id=area_id.strip(),
                                               status='not_polled', last_success_at=None,
                                               last_error_type=None, state=None)
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS care_sensor_cursor (
                            entity_id TEXT PRIMARY KEY,
                            area_id TEXT NOT NULL,
                            active_state TEXT NOT NULL,
                            last_state TEXT NOT NULL,
                            last_updated TEXT NOT NULL,
                            last_changed TEXT NOT NULL,
                            initialized_at REAL NOT NULL
                          )''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(care_sensor_cursor)')}
            if 'last_changed' not in columns:
                # An old cursor only knows when its last snapshot was updated.
                db.execute("ALTER TABLE care_sensor_cursor ADD COLUMN last_changed TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            yield db

    @staticmethod
    def _timestamp(value):
        if not isinstance(value, str):
            return None
        try:
            moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if moment.tzinfo is None:
                return None
            timestamp = moment.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        return timestamp if 0 <= timestamp <= 253402300799 else None

    @staticmethod
    def _event_id(entity_id, last_changed):
        digest = hashlib.sha256((entity_id + '\0' + last_changed).encode('utf-8')).hexdigest()[:32]
        return 'ha-' + digest

    def health(self):
        with self.health_lock:
            return [dict(item) for item in self.poll_health.values()]

    def _set_health(self, entity_id, *, status, state=None, error_type=None, success_at=None):
        with self.health_lock:
            value = self.poll_health[entity_id]
            value['status'] = status
            value['state'] = state
            value['last_error_type'] = error_type
            if success_at is not None:
                value['last_success_at'] = success_at

    def poll_once(self, *, stop=None):
        incidents = []
        for entity_id, config in self.sources.items():
            if stop is not None and stop.is_set():
                break
            try:
                state = self.state_reader.get_state(entity_id)
            except (HAError, OSError, ValueError) as exc:
                self._set_health(entity_id, status='error', error_type=type(exc).__name__)
                continue
            if (not isinstance(state, dict) or state.get('entity_id') != entity_id
                    or state.get('state') not in ('on', 'off')):
                self._set_health(entity_id, status='unavailable',
                                 error_type='invalid_sensor_state')
                continue

            current_state = state['state']
            last_updated = state.get('last_updated')
            last_changed = state.get('last_changed')
            occurred_at = self._timestamp(last_changed)
            updated_at = self._timestamp(last_updated)
            if occurred_at is None or updated_at is None or occurred_at > updated_at:
                self._set_health(entity_id, status='unavailable', error_type='invalid_sensor_timestamp')
                continue
            try:
                incident = None
                with self._db() as db:
                    previous = db.execute('SELECT * FROM care_sensor_cursor WHERE entity_id=?',
                                          (entity_id,)).fetchone()
                    previous_update = self._timestamp(previous['last_updated']) if previous else None
                    if previous_update is not None and updated_at < previous_update:
                        self._set_health(entity_id, status='unavailable', error_type='stale_sensor_state')
                        continue
                    if current_state == config['active_state'] and self._is_new_activation(
                            previous, previous_update, current_state, occurred_at):
                        incident = self.care_store.create_event(
                            self._event_id(entity_id, last_changed),
                            area_id=config['area_id'],
                            occurred_at=occurred_at,
                            source='home_assistant',
                            source_entity_id=entity_id,
                        )
                    db.execute('''INSERT INTO care_sensor_cursor
                                  (entity_id, area_id, active_state, last_state, last_updated,
                                   last_changed, initialized_at)
                                  VALUES (?, ?, ?, ?, ?, ?, ?)
                                  ON CONFLICT(entity_id) DO UPDATE SET
                                    area_id=excluded.area_id,
                                    active_state=excluded.active_state,
                                    last_state=excluded.last_state,
                                    last_updated=excluded.last_updated,
                                    last_changed=excluded.last_changed''',
                               (entity_id, config['area_id'], config['active_state'],
                                current_state, last_updated, last_changed, self.now()))
            except (sqlite3.Error, ValueError) as exc:
                self._set_health(entity_id, status='error', error_type=type(exc).__name__)
                continue
            if incident is not None:
                incidents.append(incident)
            self._set_health(entity_id, status='ok', state=current_state, success_at=self.now())
        return incidents

    def _is_new_activation(self, previous, previous_update, current_state, occurred_at):
        if previous is None or previous['last_state'] != current_state:
            return True
        if previous['last_changed']:
            return self._timestamp(previous['last_changed']) != occurred_at
        # Preserve the last active alarm when the old snapshot already observed it.
        return previous_update is not None and occurred_at > previous_update

"""Persist and dispatch explicitly approved one-time device actions."""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
import time
import uuid

from capabilities import validate_actions
from proposal import canonical, digest, validate_payload


_COMPLETED = {'succeeded', 'verified_after_unknown', 'rejected', 'expired', 'unknown'}


def _configuration(entry):
    return {key: value for key, value in entry.items() if key != 'catalog_revision'}


class LightScheduler:
    delay_seconds = 10
    draft_ttl_seconds = 30
    max_lateness_seconds = 10
    max_delay_seconds = 7 * 24 * 60 * 60

    def __init__(self, db_path, controller, *, now=time.time, read_state=None):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.controller = controller
        self.now = now
        self.read_state = read_state
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS light_schedules (
                schedule_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
                entity_id TEXT NOT NULL, entity_configuration TEXT NOT NULL,
                service TEXT NOT NULL, delay_seconds INTEGER NOT NULL,
                created_at REAL NOT NULL, expires_at REAL NOT NULL,
                status TEXT NOT NULL, execute_at REAL, request_id TEXT NOT NULL UNIQUE,
                receipt TEXT
            )''')
            db.execute('BEGIN IMMEDIATE')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(light_schedules)')}
            if 'action_data' not in columns:
                db.execute("ALTER TABLE light_schedules ADD COLUMN action_data TEXT NOT NULL DEFAULT '{}'")
            if 'requested_at' not in columns:
                db.execute('ALTER TABLE light_schedules ADD COLUMN requested_at REAL')
            if 'trigger' not in columns:
                db.execute('ALTER TABLE light_schedules ADD COLUMN trigger TEXT')
                db.execute('ALTER TABLE light_schedules ADD COLUMN last_token TEXT')
                db.execute('ALTER TABLE light_schedules ADD COLUMN last_signal TEXT')
                db.execute('ALTER TABLE light_schedules ADD COLUMN rule_expires_at REAL')
            if 'action_plan' not in columns:
                db.execute('ALTER TABLE light_schedules ADD COLUMN action_plan TEXT')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _get(db, schedule_id):
        row = db.execute('SELECT * FROM light_schedules WHERE schedule_id=?', (schedule_id,)).fetchone()
        if row is None:
            raise KeyError(schedule_id)
        value = dict(row)
        value.pop('entity_configuration')
        value['data'] = json.loads(value.pop('action_data'))
        plan = value.pop('action_plan')
        value['actions'] = (json.loads(plan) if plan is not None else
                            [{key: value[key] for key in ('entity_id', 'service', 'data')}])
        value['trigger'] = json.loads(value['trigger']) if value['trigger'] else None
        value.pop('last_token')
        value.pop('last_signal')
        if value['receipt'] is not None:
            value['receipt'] = json.loads(value['receipt'])
        return value

    def _entity(self, entity_id):
        return next((entry for entry in self.controller.catalog if entry['entity_id'] == entity_id
                     and entry.get('available') is True), None)

    def prepare(self, entity_id, service, delay_seconds=10):
        if service not in ('light.turn_on', 'light.turn_off'):
            raise ValueError('only configured light on/off actions can be scheduled')
        if type(delay_seconds) is not int or delay_seconds != self.delay_seconds:
            raise ValueError('only a ten-second delay is supported')
        return self.prepare_action(dict(entity_id=entity_id, service=service, data={}), delay_seconds=delay_seconds)

    def prepare_action(self, action, *, delay_seconds=None, execute_at=None, trigger=None):
        return self._prepare([action], delay_seconds=delay_seconds, execute_at=execute_at, trigger=trigger)

    def prepare_actions(self, actions, *, delay_seconds):
        """Prepare one confirmation for an ordered plan with a shared relative delay."""
        return self._prepare(actions, delay_seconds=delay_seconds)

    def _prepare(self, actions, *, delay_seconds=None, execute_at=None, trigger=None):
        if sum(value is not None for value in (delay_seconds, execute_at, trigger)) != 1:
            raise ValueError('provide exactly one schedule trigger')
        created = self.now()
        if delay_seconds is not None and (
                type(delay_seconds) is not int or not 1 <= delay_seconds <= self.max_delay_seconds):
            raise ValueError('unsupported schedule delay')
        if execute_at is not None and (
                type(execute_at) not in (float, int) or not math.isfinite(execute_at)
                or not created < execute_at <= created + self.max_delay_seconds):
            raise ValueError('schedule must be within the next seven days')
        catalog = self.controller.catalog
        actions = validate_payload(dict(result_kind='proposal', actions=actions, reason='scheduled action'),
                                   catalog)['actions']
        entity_ids = [action['entity_id'] for action in actions]
        configurations = {}
        for entity_id in entity_ids:
            entry = self._entity(entity_id)
            if entry is None or entry.get('kind') not in ('light', 'cover', 'switch', 'climate', 'fan'):
                raise ValueError('unsupported scheduled entity')
            configurations[entity_id] = _configuration(entry)
        if trigger is not None and (
                not isinstance(trigger, dict) or set(trigger) != {'entity_id', 'target_state'}
                or not isinstance(trigger['entity_id'], str) or trigger['entity_id'] in configurations
                or trigger['target_state'] not in ('on', 'off', 'open', 'closed')):
            raise ValueError('unsupported state trigger')
        state = self.controller.snapshot(entity_ids)
        validate_actions(actions, self.controller.catalog, state)
        schedule_id = uuid.uuid4().hex
        expiry = created + self.draft_ttl_seconds
        action = actions[0]
        entity_id = action['entity_id']
        card = dict(schedule_id=schedule_id, delay_seconds=delay_seconds, requested_at=execute_at,
                    trigger=trigger, expires_at=expiry)
        # A null action_plan keeps the original single-action storage and digest format.
        if len(actions) == 1:
            plan = None
            configuration = canonical(configurations[entity_id])
            card_digest = digest(dict(card, action=action, entity_configuration=configuration))
        else:
            plan = canonical(actions)
            configuration = canonical(configurations)
            card_digest = digest(dict(card, actions=actions, entity_configurations=configurations))
        with self._db() as db:
            db.execute('''INSERT INTO light_schedules
                          (schedule_id, digest, entity_id, entity_configuration, service, delay_seconds,
                           created_at, expires_at, status, request_id, action_data, requested_at, trigger, action_plan)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_confirmation', ?, ?, ?, ?, ?)''',
                       (schedule_id, card_digest, entity_id, configuration, action['service'], delay_seconds or 0,
                        created, expiry, 'schedule-' + schedule_id, canonical(action['data']), execute_at,
                        canonical(trigger) if trigger is not None else None, plan))
            return self._get(db, schedule_id)

    def confirm(self, schedule_id, digest):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._get(db, schedule_id)
            if digest != task['digest']:
                raise ValueError('schedule digest mismatch')
            if task['status'] == 'awaiting_confirmation':
                now = self.now()
                if now >= task['expires_at'] or (task['requested_at'] is not None and now >= task['requested_at']):
                    db.execute("UPDATE light_schedules SET status='expired' WHERE schedule_id=?", (schedule_id,))
                elif task['trigger'] is not None:
                    db.execute("UPDATE light_schedules SET status='armed', rule_expires_at=? WHERE schedule_id=?",
                               (now + self.max_delay_seconds, schedule_id))
                else:
                    db.execute("UPDATE light_schedules SET status='scheduled', execute_at=? WHERE schedule_id=?",
                               (task['requested_at'] if task['requested_at'] is not None
                                else now + task['delay_seconds'], schedule_id))
            return self._get(db, schedule_id)

    def cancel(self, schedule_id):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._get(db, schedule_id)
            if task['status'] in ('awaiting_confirmation', 'scheduled', 'armed'):
                db.execute("UPDATE light_schedules SET status='cancelled' WHERE schedule_id=?", (schedule_id,))
            return self._get(db, schedule_id)

    def list_schedules(self):
        with self._db() as db:
            ids = db.execute('SELECT schedule_id FROM light_schedules ORDER BY created_at DESC, schedule_id').fetchall()
            return [self._get(db, row['schedule_id']) for row in ids]

    def run_due(self, *, read_state=None):
        if read_state is None:
            read_state = self.read_state
        now = self.now()
        with self._db() as db:
            db.execute("UPDATE light_schedules SET status='expired' WHERE status='awaiting_confirmation' AND expires_at<=?",
                       (now,))
            db.execute("UPDATE light_schedules SET status='expired' WHERE status='armed' AND rule_expires_at<=?",
                       (now,))
            ids = db.execute("""SELECT schedule_id FROM light_schedules WHERE status='running'
                             OR (status='scheduled' AND execute_at<=?) ORDER BY execute_at""", (now,)).fetchall()
        finished = []
        for row in ids:
            schedule_id = row['schedule_id']
            # The shared process lock distinguishes an interrupted worker from an active one.
            with self.controller.execution._request_guard('scheduler-worker-' + schedule_id) as acquired:
                if acquired:
                    result = self._run_one(schedule_id, read_state)
                    if result is not None:
                        finished.append(result)
        return finished

    def observe_rules(self, read_state):
        """Poll current observations. A new baseline after startup never triggers a write."""
        with self._db() as db:
            db.execute("UPDATE light_schedules SET status='expired' WHERE status='armed' AND rule_expires_at<=?",
                       (self.now(),))
            armed = [self._get(db, row['schedule_id']) for row in db.execute(
                "SELECT schedule_id FROM light_schedules WHERE status='armed'"
            ).fetchall()]
        observations = {}
        for task in armed:
            trigger = task['trigger']
            entity = trigger['entity_id']
            if entity not in observations:
                try:
                    observations[entity] = read_state(entity)
                except (OSError, KeyError, ValueError):
                    observations[entity] = {}
            self._observe_rule(task, observations[entity])

    def reset_observation_baselines(self):
        with self._db() as db:
            db.execute("UPDATE light_schedules SET last_signal=NULL,last_token=NULL WHERE status='armed'")

    def observe_transition(self, previous, observation):
        """Accept a new edge from the synchronized HA stream, without replaying a snapshot."""
        entity = observation.get('entity_id')
        old_signal = previous.get('state')
        if (not isinstance(entity, str) or previous.get('entity_id') != entity
                or old_signal not in ('on', 'off', 'open', 'closed')):
            return
        with self._db() as db:
            armed = [self._get(db, row['schedule_id']) for row in db.execute(
                "SELECT schedule_id FROM light_schedules WHERE status='armed'"
            ).fetchall()]
        for task in armed:
            if task['trigger']['entity_id'] == entity:
                self._observe_rule(task, observation, previous_signal=old_signal)

    def _observe_rule(self, task, observation, *, previous_signal=None):
        signal = observation.get('state')
        token = observation.get('last_updated')
        observed_at = observation.get('observed_at')
        if (signal not in ('on', 'off', 'open', 'closed') or not isinstance(token, str) or not token
                or observation.get('read_error_type') or type(observed_at) not in (float, int)
                or not 0 <= self.now() - observed_at <= self.max_lateness_seconds):
            signal = token = None
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status,last_signal,last_token,rule_expires_at FROM light_schedules '
                             'WHERE schedule_id=?', (task['schedule_id'],)).fetchone()
            if row['status'] != 'armed':
                return
            if row['rule_expires_at'] <= self.now():
                db.execute("UPDATE light_schedules SET status='expired' WHERE schedule_id=?", (task['schedule_id'],))
                return
            baseline = previous_signal if previous_signal is not None else row['last_signal']
            if previous_signal is not None and (
                    signal is None or observed_at < row['rule_expires_at'] - self.max_delay_seconds):
                return
            changed = (signal is not None and baseline is not None and token != row['last_token']
                       and signal != baseline)
            if changed and signal == task['trigger']['target_state']:
                request_id = 'schedule-' + task['schedule_id'] + '-' + digest(token)[:16]
                db.execute("UPDATE light_schedules SET status='scheduled',execute_at=?,last_signal=?,last_token=?,"
                           "request_id=? WHERE schedule_id=?", (self.now(), signal, token, request_id, task['schedule_id']))
            elif token != row['last_token']:
                db.execute('UPDATE light_schedules SET last_signal=?,last_token=? WHERE schedule_id=?',
                           (signal, token, task['schedule_id']))

    def _run_one(self, schedule_id, read_state):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._get(db, schedule_id)
            if task['status'] not in ('scheduled', 'running'):
                return None
            recovery = task['status'] == 'running'
            record = db.execute(
                'SELECT entity_configuration,last_token FROM light_schedules WHERE schedule_id=?',
                (schedule_id,),
            ).fetchone()
            db.execute("UPDATE light_schedules SET status='running' WHERE schedule_id=?", (schedule_id,))

        if recovery:
            receipt = self.controller.receipt(task['request_id'])
            if receipt is None or receipt['status'] not in _COMPLETED:
                receipt = dict(status='unknown', reason='scheduled_dispatch_interrupted')
        else:
            receipt = self._dispatch(task, record, read_state)
        with self._db() as db:
            final = receipt['status']
            if task['trigger'] is not None and final in ('succeeded', 'verified_after_unknown', 'rejected'):
                final = 'armed' if self.now() < task['rule_expires_at'] else 'expired'
            db.execute("UPDATE light_schedules SET status=?, receipt=? WHERE schedule_id=? AND status='running'",
                       (final, canonical(receipt), schedule_id))
            return self._get(db, schedule_id)

    def _dispatch(self, task, record, read_state):
        deadline = task['execute_at'] + self.max_lateness_seconds
        if task['rule_expires_at'] is not None:
            deadline = min(deadline, task['rule_expires_at'])
        if self.now() > deadline:
            return dict(status='expired', reason='schedule_missed_execution_window')
        actions = task['actions']
        entity_ids = [action['entity_id'] for action in actions]
        configurations = json.loads(record['entity_configuration'])
        if len(actions) == 1:
            configurations = {entity_ids[0]: configurations}
        for entity_id in entity_ids:
            entry = self._entity(entity_id)
            expected = _configuration(configurations[entity_id])
            if entry is None or canonical(_configuration(entry)) != canonical(expected):
                return dict(status='rejected', reason='scheduled_entity_configuration_changed')
        try:
            if task['trigger'] is not None:
                if read_state is None:
                    return dict(status='unknown', reason='scheduled_trigger_observation_unavailable')
                condition = read_state(task['trigger']['entity_id'])
                observed_at = condition.get('observed_at')
                if (condition.get('state') != task['trigger']['target_state']
                        or condition.get('read_error_type') or condition.get('last_updated') != record['last_token']
                        or type(observed_at) not in (int, float)
                        or not 0 <= self.now() - observed_at <= self.max_lateness_seconds):
                    return dict(status='rejected', reason='scheduled_trigger_no_longer_matches')
            fresh = self.controller.snapshot(entity_ids)
            validate_payload(dict(result_kind='proposal', actions=actions, reason='scheduled action'),
                             self.controller.catalog, states=fresh)
        except (OSError, ValueError, KeyError, AttributeError):
            return dict(status='rejected', reason='scheduled_action_no_longer_valid')
        if self.now() >= deadline:
            return dict(status='expired', reason='schedule_missed_execution_window')
        budget_expiry = self.controller.execution.now() + max(0, deadline - self.now())
        return self.controller.execution.execute(
            task['request_id'], actions, fresh, authorized=True, authorization_expires_at=budget_expiry,
        )

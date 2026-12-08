import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import unittest

from ha_registry import HomeAssistantRegistry
from web_demo import DemoApp


class HAAutomationEventTests(unittest.TestCase):
    def test_snapshot_is_quiet_and_only_new_matching_event_is_dispatched(self):
        with TemporaryDirectory() as directory:
            app = DemoApp(Path(directory), 'operator', 'tool')
            registry = HomeAssistantRegistry('http://127.0.0.1:8123', 'test-only')
            entity = 'binary_sensor.front_door'
            now = time()
            app.scheduler.now = lambda: now

            def state(value, version):
                return dict(entity_id=entity, state=value,
                            last_updated=datetime.fromtimestamp(now + (version - 2) / 10, timezone.utc).isoformat())
            responses = {'subscribe_events': None, 'config/area_registry/list': [],
                         'config/device_registry/list': [], 'config/entity_registry/list': [],
                         'get_states': [state('off', 1)]}

            class Socket:
                def __init__(self):
                    self.frames = [{'type': 'auth_required'}]

                def send(self, raw):
                    data = json.loads(raw)
                    if data['type'] == 'auth':
                        self.frames.append({'type': 'auth_ok'})
                    else:
                        self.frames.append(dict(type='result', id=data['id'], success=True,
                                                result=responses[data['type']]))

                def recv(self, timeout):
                    return json.dumps(self.frames.pop(0))

            draft = app.operator_proposal('当入户门磁打开时，就打开门口灯', 'owner')
            app.scheduler.confirm(draft['schedule_id'], draft['digest'])
            registry.load(Socket())
            events = []
            registry.on_state_change = lambda old, new: events.append((old, new))
            self.assertEqual(events, [])

            def update(previous, current):
                registry.handle_event({'event': {'event_type': 'state_changed', 'data': {
                    'entity_id': entity, 'old_state': previous, 'new_state': current}}})

            update(state('off', 1), state('on', 2))
            update(state('off', 1), state('on', 2))
            update(state('on', 2), state('off', 1))
            self.assertEqual(len(events), 1)
            for previous, current in events:
                app.scheduler.observe_transition(previous, {**current, 'observed_at': now})
            reading = lambda _: {**state('on', 2), 'observed_at': now}
            self.assertEqual(app.scheduler.run_due(read_state=reading)[0]['receipt']['status'], 'succeeded')
            self.assertEqual(app.controller.client.calls, 1)
            self.assertEqual(app.scheduler.run_due(read_state=reading), [])

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from cli import DEFAULT_CATALOG, DEFAULT_STATES
from controller import Controller, SoftwareClient
from scheduler import LightScheduler


MULTI_ACTIONS = [
    {'entity_id': 'light.reading', 'service': 'light.turn_on', 'data': {'brightness_pct': 35}},
    {'entity_id': 'cover.study', 'service': 'cover.open_cover', 'data': {}},
]


class LightSchedulerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'schedules.sqlite'
        self.client = SoftwareClient(DEFAULT_STATES)
        self.controller = Controller(directory.name, DEFAULT_CATALOG, self.client)
        self.now = 1000.0
        self.scheduler = self.reopen()

    def reopen(self):
        return LightScheduler(self.path, self.controller, now=lambda: self.now)

    def prepare(self):
        return self.scheduler.prepare('light.reading', 'light.turn_on', 10)

    def test_confirmation_and_persistence(self):
        draft = self.prepare()
        self.now += 2
        self.assertEqual(self.scheduler.run_due(), [])
        with self.assertRaises(ValueError):
            self.scheduler.confirm(draft['schedule_id'], 'invalid')
        task = self.scheduler.confirm(draft['schedule_id'], draft['digest'])
        self.assertEqual(task['execute_at'], 1012)
        self.now = 1011
        self.assertEqual(self.reopen().run_due(), [])
        self.now = 1012
        finished, = self.reopen().run_due()
        self.assertEqual(finished['status'], 'succeeded')
        self.assertEqual(finished['receipt']['steps'][0]['status'], 'verified')
        self.assertEqual(self.client.get_state('light.reading')['state'], 'on')
        self.assertEqual(self.reopen().run_due(), [])
        self.assertEqual(self.client.calls, 1)

    def test_cancellation_prevents_dispatch(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        self.assertEqual(self.scheduler.cancel(task['schedule_id'])['status'], 'cancelled')
        self.now += 10
        self.assertEqual(self.scheduler.run_due(), [])
        self.assertEqual(self.client.calls, 0)

    def test_competing_workers_dispatch_once(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        worker = self.reopen()
        self.now += 10
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda scheduler: scheduler.run_due(), [worker, self.scheduler]))
        self.assertEqual(sum(map(len, responses)), 1)
        self.assertEqual(self.client.calls, 1)

    def test_shared_delay_dispatches_the_persisted_plan_once(self):
        draft = self.scheduler.prepare_actions(MULTI_ACTIONS, delay_seconds=7)
        self.now += 3
        restarted = self.reopen()
        self.assertEqual(restarted.list_schedules()[0]['actions'], MULTI_ACTIONS)
        self.assertEqual(restarted.run_due(), [])
        self.assertEqual(self.client.calls, 0)
        confirmed = restarted.confirm(draft['schedule_id'], draft['digest'])
        self.assertEqual(confirmed['execute_at'], 1010)
        self.now = 1009
        self.assertEqual(self.reopen().run_due(), [])
        self.now = 1010
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda worker: worker.run_due(), [self.reopen(), restarted]))
        finished, = [task for result in results for task in result]
        self.assertEqual(finished['status'], 'succeeded')
        self.assertEqual([step['entity_id'] for step in finished['receipt']['steps']],
                         ['light.reading', 'cover.study'])
        self.assertEqual(self.client.get_state('light.reading')['attributes']['brightness'], 89)
        self.assertEqual(self.client.get_state('cover.study')['state'], 'open')
        self.assertEqual(self.reopen().run_due(), [])
        self.assertEqual(self.client.calls, 2)

    def test_cancelling_one_schedule_cancels_its_full_plan(self):
        draft = self.scheduler.prepare_actions(MULTI_ACTIONS, delay_seconds=7)
        self.scheduler.confirm(draft['schedule_id'], draft['digest'])
        cancelled = self.reopen().cancel(draft['schedule_id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['actions'], MULTI_ACTIONS)
        self.now += 7
        self.assertEqual(self.reopen().run_due(), [])
        self.assertEqual(self.client.calls, 0)

    def test_invalid_action_rejects_the_plan_before_persistence(self):
        light, cover = MULTI_ACTIONS
        for actions in ([], [light, light], [light, {**cover, 'service': 'light.turn_on'}],
                        [light, {**cover, 'entity_id': 'cover.missing'}], [light, {'data': {}}]):
            with self.subTest(actions=actions), self.assertRaises(ValueError):
                self.scheduler.prepare_actions(actions, delay_seconds=7)
        self.assertEqual(self.reopen().list_schedules(), [])
        self.assertEqual(self.client.calls, 0)

    def test_configuration_change_to_second_entity_rejects_the_full_plan(self):
        draft = self.scheduler.prepare_actions(MULTI_ACTIONS, delay_seconds=7)
        self.scheduler.confirm(draft['schedule_id'], draft['digest'])
        self.controller.catalog[2]['room'] = '门口'
        self.now += 7
        finished, = self.reopen().run_due()
        self.assertEqual(finished['status'], 'rejected')
        self.assertEqual(self.client.calls, 0)

    def test_interrupted_dispatch_is_not_retried(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        self.now += 10
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE light_schedules SET status='running' WHERE schedule_id=?",
                               (task['schedule_id'],))
        recovered, = self.reopen().run_due()
        self.assertEqual(recovered['status'], 'unknown')
        self.assertEqual(self.client.calls, 0)

    def test_missed_action_expires_after_restart(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        self.now += 21
        finished, = self.reopen().run_due()
        self.assertEqual(finished['status'], 'expired')
        self.assertEqual(self.client.calls, 0)

    def test_changed_entity_configuration_rejects_approved_task(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        self.controller.catalog[0]['room'] = '门口'
        self.now += 10
        finished, = self.reopen().run_due()
        self.assertEqual(finished['status'], 'rejected')
        self.assertEqual(self.client.calls, 0)

    def test_registry_reconnect_does_not_cancel_unchanged_entity(self):
        self.controller.catalog[0]['catalog_revision'] = 1
        draft = self.prepare()
        self.scheduler.confirm(draft['schedule_id'], draft['digest'])
        self.controller.catalog[0]['catalog_revision'] = 2
        self.now += 10
        finished, = self.reopen().run_due()
        self.assertEqual(finished['status'], 'succeeded')
        self.assertEqual(self.client.calls, 1)

    def test_restart_reuses_readback_verified_receipt(self):
        task = self.prepare()
        self.scheduler.confirm(task['schedule_id'], task['digest'])
        self.now += 10
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE light_schedules SET status='running' WHERE schedule_id=?",
                               (task['schedule_id'],))
        self.controller.receipt = lambda request_id: {'status': 'verified_after_unknown', 'request_id': request_id}
        recovered, = self.reopen().run_due()
        self.assertEqual(recovered['status'], 'verified_after_unknown')
        self.assertEqual(self.client.calls, 0)

    def test_rejects_non_light_or_delays_outside_ten_seconds(self):
        for entity, service, delay in [('cover.study', 'cover.open_cover', 10),
                                       ('light.missing', 'light.turn_on', 10),
                                       ('light.reading', 'light.turn_on', 5)]:
            with self.subTest(entity=entity, service=service, delay=delay), self.assertRaises(ValueError):
                self.scheduler.prepare(entity, service, delay)

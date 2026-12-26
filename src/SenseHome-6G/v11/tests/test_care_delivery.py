import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from care import CareStore, voice_help_requested
from care_delivery import Outbox, webhook
from fall_demo import FallCandidate

SENSOR = 'binary_sensor.bedside'
DEST = 'test'


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.clock = 1000
        self.store = CareStore(Path(folder.name) / 'care.sqlite', now=lambda: self.clock)
        self.box = Outbox(self.store)
        self.box.subscribe(SENSOR, DEST)

    def event(self, key='ha-1', sensor=SENSOR, **kw):
        return self.store.create_event(key, source='home_assistant', source_entity_id=sensor, **kw)

    def deliver(self, send):
        return self.box.deliver_one(SENSOR, DEST, send)

    def test_no_simulated_unselected_legacy_or_stale_events(self):
        self.store.create_event('demo')
        self.store.create_event('video', scenario='fall')
        self.event('ha-2', 'binary_sensor.other')
        self.event('stale', occurred_at=100)
        self.event('future', occurred_at=1016)
        self.box.disarm(SENSOR)
        self.event('inactive')
        self.box.subscribe(SENSOR, DEST)
        self.clock += 31
        self.assertIsNone(self.deliver(self.fail))
        self.assertEqual(self.box.status()['counts'], {})

    def test_ack_stops_pending_retries_and_escalation(self):
        self.event()
        self.assertEqual(self.deliver(lambda _: False), 'queued')
        self.store.acknowledge('ha-1')
        self.clock += 60
        self.assertIsNone(self.deliver(self.fail))
        self.assertEqual(self.box.status()['counts'], {'cancelled': 1})

    def test_at_least_once_retry_same_key_and_escalation_different_key(self):
        observed = []

        def sender(body):
            observed.append(body)
            if len(observed) == 1:
                raise TimeoutError
            return True
        self.event()
        self.event()
        self.assertEqual(self.deliver(sender), 'queued')
        self.assertIsNone(self.deliver(sender))
        self.clock += 1
        self.box = Outbox(self.store)
        self.assertEqual(self.deliver(sender), 'accepted')
        self.clock += 30
        self.assertEqual(self.deliver(sender), 'accepted')
        self.assertIsNone(self.deliver(sender))
        self.assertEqual(observed[0], observed[1])
        self.assertNotEqual(observed[2]['delivery_id'], observed[0]['delivery_id'])
        self.assertEqual(observed[2]['kind'], 'escalation')
        self.assertNotIn('area_id', observed[0])
        self.assertNotIn('source_entity_id', observed[0])
        self.assertEqual(self.box.status()['counts'], {'accepted': 2})

    def test_bound_retry_and_expiration(self):
        self.event()
        for n in range(5):
            self.assertEqual(self.deliver(lambda _: False), 'failed' if n == 4 else 'queued')
            self.clock += 2**n
        self.clock += 250
        self.assertIsNone(self.deliver(self.fail))
        self.assertEqual(self.box.status()['counts'], {'failed': 1, 'expired': 1})

    def test_no_retarget_or_disarmed_escalation(self):
        with self.assertRaises(ValueError):
            self.box.subscribe('input_boolean.sos', DEST)
        with self.assertRaises(ValueError):
            self.box.subscribe(SENSOR, 'replacement')
        self.event()
        self.assertIsNone(self.box.deliver_one(SENSOR, 'replacement', self.fail))
        self.box.disarm(SENSOR)
        self.box.subscribe(SENSOR, DEST)
        self.clock += 31
        self.assertIsNone(self.deliver(self.fail))

    def test_inflight_network_never_blocks_ack_or_allows_second_claim(self):
        self.event()
        ready, done = threading.Event(), threading.Event()
        outcome = []

        def send(_):
            ready.set()
            done.wait(3)
            return True

        worker = threading.Thread(target=lambda: outcome.append(self.deliver(send)))
        worker.start()
        try:
            self.assertTrue(ready.wait(2))
            self.assertIsNone(self.deliver(self.fail))
            self.store.acknowledge('ha-1')
        finally:
            done.set()
            worker.join(3)
        self.assertEqual(outcome, ['superseded'])

    def test_lease_recovery(self):
        self.event()
        with self.assertRaises(SystemExit):
            self.deliver(lambda _: exit_process())
        self.assertIsNone(self.deliver(self.fail))
        self.clock += 21
        self.assertEqual(Outbox(self.store).deliver_one(SENSOR, DEST, lambda _: True), 'accepted')

    def test_require_https_and_matching_receipt(self):
        for bad in ('http://test', 'https://host/path?key=test', 'https://u@host', 'https://host/path#x'):
            with self.assertRaises(ValueError):
                webhook(bad, 'x'*20)
        _, send = webhook('https://example.invalid/notify', 'x'*20)
        with patch('care_delivery.HTTPSConnection') as conn:
            reply = conn.return_value.getresponse.return_value
            body = dict(delivery_id='key')
            reply.status = 302
            self.assertFalse(send(body))
            reply.status = 200
            reply.read.return_value = b'{}'
            self.assertFalse(send(body))
            reply.read.return_value = json.dumps(dict(accepted=True, delivery_id='key')).encode()
            self.assertTrue(send(body))
            self.assertEqual(conn.return_value.request.call_args.args[-1]['Idempotency-Key'], 'key')


def exit_process():
    raise SystemExit


class CandidateTests(unittest.TestCase):
    def test_visible_standing_legs_filter_bend(self):
        state = FallCandidate()
        state.observe(0, 0, .2, .5, .9)
        self.assertFalse(any(state.observe(k/10, .2, 0, .6, .89) for k in range(1, 15)))

    def test_bending_without_hip_descent(self):
        state = FallCandidate()
        self.assertFalse(state.observe(0, 0, .21, .45))
        self.assertFalse(any(state.observe(k / 10, .2, 0, .45) for k in range(1, 20)))

    def test_toward_camera_and_debounce(self):
        state = FallCandidate()
        observed = []
        for n in range(30):
            if n % 12 == 0:
                state.observe(n / 10, 0, .2, .47)
            else:
                observed.append(state.observe(n / 10, .01, -.04, .7))
        self.assertEqual(sum(observed), 1)

    def test_invalid_landmarks_reject_stale_stance(self):
        state = FallCandidate()
        state.observe(0, 0, .2, .47)
        state.observe(.1, float('nan'), 0, .7)
        self.assertFalse(any(state.observe(k / 10, .2, 0, .7) for k in range(2, 15)))

    def test_voice_finite_grammar_not_substring(self):
        rules = json.loads((Path(__file__).resolve().parents[1] / 'voice_grammar.json').read_text(encoding='utf8'))
        self.assertTrue(all(voice_help_requested(s) for s in rules['help']))
        self.assertFalse(any(voice_help_requested(s) for s in rules['ignore']))
        self.assertTrue(voice_help_requested('我摔倒了，快来帮我！'))
        self.assertFalse(voice_help_requested('请播放一首我摔倒了快来帮我'))

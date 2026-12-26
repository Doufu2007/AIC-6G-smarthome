import copy
import unittest

from verify_ha_light import verify_light


class VerifyLightTests(unittest.TestCase):
    def setUp(self):
        self.entity = 'light.study'
        self.state = dict(state='off', attributes={}, last_updated='before')
        self.dispatches = 0
        self.confirmations = {}
        self.ignore_duplicate = False

    def gateway(self, endpoint, body=None):
        expected = dict(entity_id=self.entity, service='light.turn_on', data={'brightness_pct': 40})
        if endpoint == 'devices':
            return dict(mode='home-assistant', devices=[dict(entity_id=self.entity, access='control', room='书房')])
        if endpoint == 'proposals' and 'request_id' not in body:
            return dict(status='awaiting_confirmation', actions=[expected], proposal_id='p', digest='d')
        key = body['request_id']
        if key in self.confirmations and not self.ignore_duplicate:
            return {**self.confirmations[key], 'duplicate': True}
        duplicate = key in self.confirmations
        self.dispatches += 1
        self.state.update(state='on', attributes={'brightness': 102}, last_updated='after')
        result = dict(status='succeeded', request_id=key, duplicate=duplicate, auto_authorized=endpoint == 'proposals',
                      steps=[{**expected, 'status': 'verified'}])
        self.confirmations[key] = result
        return result

    def run_probe(self, preauthorized):
        return verify_light(self.gateway, lambda _: copy.deepcopy(self.state), lambda: self.dispatches,
                            entity=self.entity, text='把书房灯调到四成', target=40, preauthorized=preauthorized)

    def test_preauthorized_replay_returns_one_home_assistant_dispatch(self):
        result = self.run_probe(preauthorized=True)
        self.assertEqual(result['ha_dispatches'], 1)
        self.assertEqual(result['independent_ha_readback']['brightness'], 102)
        self.assertTrue(result['replay_duplicate'])

    def test_duplicate_receipt_cannot_mask_a_second_home_assistant_dispatch(self):
        self.ignore_duplicate = True
        with self.assertRaisesRegex(ValueError, 'Repeating the same request'):
            self.run_probe(preauthorized=False)


    def lux_trial(self, values, age=0):
        from datetime import datetime, timezone, timedelta
        from time import sleep
        def reader(entity):
            if entity == self.entity:
                return copy.deepcopy(self.state)
            sleep(.002)
            return dict(entity_id=entity, state=values[int(self.dispatches>0)],
                        last_updated=(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat(),
                        attributes=dict(unit_of_measurement='lx',device_class='illuminance'))
        return verify_light(self.gateway, reader, lambda: self.dispatches, entity=self.entity,
                            text='test',target=40,preauthorized=False,lux_sensor='sensor.fixture',
                            sensor_timeout=.05)

    def test_independent_lux_evidence(self):
        report=self.lux_trial([12,53])
        self.assertEqual(report['physical_observation']['status'],'correlated_lux_change')
        self.assertEqual(self.dispatches,1)

    def test_unrelated_lux_is_inconclusive(self):
        self.assertEqual(self.lux_trial([12,11])['physical_observation']['status'],'inconclusive')
        self.assertEqual(self.dispatches,1)

    def test_stale_or_nan_baseline_blocks_dispatch(self):
        for values,age in [([12,53],40),(['NaN',53],0)]:
            with self.assertRaises(ValueError):
                self.lux_trial(values,age)
        self.assertEqual(self.dispatches,0)


if __name__ == '__main__':
    unittest.main()

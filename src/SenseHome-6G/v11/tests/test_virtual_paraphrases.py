"""Synthetic paraphrases and ambiguity checks, not a human blind evaluation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from web_demo import DemoApp


class ParaphraseTests(unittest.TestCase):
    def test_room_commands(self):
        with TemporaryDirectory() as folder:
            app = DemoApp(Path(folder), 'operator-key', 'tool-key')
            for room, entity in [('书房', 'reading'), ('阳台', 'patio'), ('卧室', 'bedroom'),
                                 ('客厅', 'living'), ('厨房', 'kitchen')]:
                for phrase, power in [
                    ('劳烦把{}的灯打开一下', 'on'), ('麻烦你帮忙关掉{}灯', 'off'),
                    ('辛苦你把{}灯打开吧', 'on'), ('能不能帮我把{}灯关掉呀', 'off'),
                    ('帮忙打开{}灯呗', 'on'), ('请帮我关掉{}灯谢谢', 'off'),
                    ('拜托你把{}灯打开', 'on'), ('麻烦您把{}灯关一下', 'off'),
                    ('先别打开{}灯', None), ('不要关掉{}灯', None),
                    ('{}灯开还是关', None), ('别动{}灯', None)]:
                    text = phrase.format(room)
                    with self.subTest(text=text):
                        result = app.operator_proposal(text, text)
                        actual = [(a['entity_id'], a['service']) for a in result.get('actions', [])]
                        expected = [('light.' + entity, 'light.turn_' + power)] if power else []
                        self.assertEqual(actual, expected)
            self.assertEqual(app.controller.client.calls, 0)

    def test_confirm_readback_and_replay_in_each_virtual_room(self):
        from uuid import uuid4
        with TemporaryDirectory() as folder:
            app = DemoApp(Path(folder), 'operator-key', 'tool-key')
            client = app.controller.client
            for room, entity in [('书房', 'reading'), ('阳台', 'patio'), ('卧室', 'bedroom'),
                                 ('客厅', 'living'), ('厨房', 'kitchen')]:
                for verb, power in [('打开', 'on'), ('关掉', 'off')]:
                    before = client.calls
                    proposal = app.operator_proposal('劳烦把' + room + '灯' + verb, 'sim')
                    self.assertEqual(client.calls, before)
                    request = dict(proposal_id=proposal['proposal_id'], digest=proposal['digest'],
                                   request_id=uuid4().hex, confirmed=True)
                    receipt = app.confirm(request, owner='sim')
                    self.assertEqual(receipt['status'], 'succeeded')
                    self.assertEqual(app.inventory.get_device_state('light.' + entity)['state'], power)
                    app.confirm(request, owner='sim')
                    self.assertEqual(client.calls, before + 1)

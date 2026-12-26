from pathlib import Path
import tempfile
import unittest
import csv
from blind_round import prepare, blind, compare, blind_row, write, load, prior_texts, normalized


class RoundTests(unittest.TestCase):
    def test_no_key_in_blind(self):
        item=blind_row(dict(status='clarification',actions='hidden',observations='hidden',
                            scenario_json='{"delay_seconds":6,"prior_turns":[{"text":"a","status":"hidden"}]}'))
        self.assertFalse(item['status'] or item['actions'] or item['observations'])
        self.assertNotIn('hidden',item['scenario_json'])
        self.assertNotIn('delay_seconds',item['scenario_json'])
        self.assertIn(normalized('请问，现在入户门磁的状态是开还是关？'),prior_texts())

    def test_synthetic_format_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'e05'
            prepare(root)
            with self.assertRaises(ValueError):
                blind(root)
            for who in 'AB':
                path=root/f'author_{who}.csv'
                with path.open(encoding='utf-8-sig',newline='') as f:
                    rows=list(csv.DictReader(f))
                for row in rows:
                    row.update(text='仅格式自测'+row['id'],status='clarification')
                with path.open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=list(rows[0]))
                    w.writeheader()
                    w.writerows(rows)
            blind(root)
            for who in 'AB':
                path=root/f'review_{who}.csv'
                with path.open(encoding='utf-8-sig',newline='') as f:
                    rows=list(csv.DictReader(f))
                self.assertTrue(all(not row['status'] for row in rows))
                for row in rows:
                    row['status']='clarification'
                with path.open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=list(rows[0]))
                    w.writeheader()
                    w.writerows(rows)
            self.assertEqual(compare(root,False)['disagreements'],0)
            self.assertEqual(compare(root,True)['cases'],120)
            self.assertEqual(len(load(root/'final.csv')),120)

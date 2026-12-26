import unittest
from field_quality import FIELDS, summarize


def sample(event=0, **kwargs):
    row=dict.fromkeys(FIELDS,'')
    row.update(site='H1234abcd',person='P1234abcd',event=f'T{event:012x}',
               consent='yes',split='test',kind='fall',truth='no',prediction='yes',exposure_s='300')
    row.update(kwargs)
    return row


class FieldQualityTests(unittest.TestCase):
    def test_empty(self):
        result=summarize([])
        self.assertEqual(len(result['gaps']),3)
        self.assertIsNone(result['test']['speech']['detected_per_positive'])

    def test_ineligible(self):
        for row in [sample(),sample(1,consent='no'),sample(1,person='unsafe'),
                    sample(1,site='H00000000',split='dev'),sample(1,person='P00000000',split='dev'),
                    sample(1,kind='speech'),sample(1,extra='private')]:
            with self.assertRaises(ValueError):
                summarize([sample(),row])

    def test_fall_exposure(self):
        result=summarize([sample(),sample(1,prediction='unknown'),sample(2,truth='yes',prediction='unknown')])
        stats=result['test']['fall']
        self.assertEqual(stats['triggered_windows_per_hour'],12)
        self.assertEqual(stats['detected_per_positive'],0)
        self.assertEqual(stats['negative_unknown'],1)
        self.assertIn('fall:unscored',result['gaps'])

    def test_far(self):
        record=sample(kind='speech',language='cantonese',distance_cm='300',noise='tv')
        result=summarize([record,sample(1,site='H00000000',person='P00000000',split='dev')])
        self.assertEqual(result['speech_strata']['distance_cm']['300_plus']['false_triggers'],1)
        self.assertEqual(result['dev_excluded'],1)
        self.assertNotIn('P1234abcd',str(result))

    def test_sos_timing(self):
        record=sample(kind='sos',truth='',prediction='',exposure_s='',accepted_ms='25')
        stats=summarize([record])['test']['sos']
        self.assertEqual(stats['accepted_ms']['median'],25)
        self.assertEqual(stats['ack_ms']['missing'],1)
        for change in [dict(ack_ms='28'),dict(seen_ms='20'),dict(seen_ms='30',ack_ms='29')]:
            with self.assertRaises(ValueError):
                summarize([dict(record,**change)])

import unittest

from fall_demo import FallCandidate


class FallTests(unittest.TestCase):
    def test_persistent_change(self):
        detector = FallCandidate()
        track = [(0, 0, .21, .45), (.25, .2, 0, .72), (.6, .21, .03, .72),
                 (1, .2, 0, .72), (1.35, .2, 0, .72)]
        self.assertEqual([detector.observe(*x) for x in track],
                         [False, False, False, True, False])

    def test_no_prior_stance_or_tracking_gap(self):
        detector = FallCandidate()
        detector.observe(0, 0, .21, .45)
        for t in (1, 1.3, 1.6, 1.9, 2.2):
            self.assertFalse(detector.observe(t, .2, 0, .72))

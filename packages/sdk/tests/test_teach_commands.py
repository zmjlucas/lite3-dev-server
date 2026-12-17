import unittest
from lite3.sdk.commands import preview


class TargetPreviewTests(unittest.TestCase):
    def test_previous_target_and_jog_have_different_origins(self):
        refs = ({'elbow': 80.}, {'elbow': 81.738})
        self.assertEqual(preview('e-30', *refs).target['elbow'], 50.)
        jog = preview('jog e-30', *refs)
        self.assertEqual(jog.args['elbow'], -30.)
        self.assertAlmostEqual(jog.target['elbow'], 51.738)
        self.assertTrue(preview('jog e-30', refs[0], {}).blocked)
        self.assertTrue(preview('e+20', *refs).blocked)
        self.assertEqual(preview('e=-30', *refs).target['elbow'], -30.)

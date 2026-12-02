"""The core runner assigns every test to exactly one worker."""
import unittest

from scripts import test_core


class CoreRunnerTests(unittest.TestCase):
    def test_worker_partition_keeps_each_test_once(self):
        first_type = type('First', (unittest.TestCase,), {'__module__': 'test_arm_angles'})
        second_type = type('Second', (unittest.TestCase,), {'__module__': 'test_camera_sessions'})
        first, second = first_type(), second_type()
        suite = unittest.TestSuite([unittest.TestSuite([first]), unittest.TestSuite([second])])
        self.assertEqual(list(test_core.partition(suite, 0)), [first])
        self.assertEqual(list(test_core.partition(suite, 1)), [second])


if __name__ == '__main__':
    unittest.main()

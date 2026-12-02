"""The core runner assigns every test to exactly one worker."""
import unittest

from scripts import test_core


class CoreRunnerTests(unittest.TestCase):
    def test_worker_partition_keeps_each_test_once(self):
        first_type = type('First', (unittest.TestCase,), {'__module__': 'test_arm_angles'})
        second_type = type('Second', (unittest.TestCase,), {'__module__': 'test_camera_sessions'})
        third_type = type('Third', (unittest.TestCase,), {'__module__': 'test_control'})
        first, second, third = first_type(), second_type(), third_type()
        suite = unittest.TestSuite([unittest.TestSuite([first]), unittest.TestSuite([second, third])])
        workers = [list(test_core.partition(suite, worker)) for worker in range(3)]
        self.assertTrue(all(workers))
        self.assertCountEqual([item for worker in workers for item in worker], [first, second, third])


if __name__ == '__main__':
    unittest.main()

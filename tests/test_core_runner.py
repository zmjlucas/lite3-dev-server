"""The core runner assigns every test to exactly one worker."""
import unittest

from scripts import test_connections, test_core


class CoreRunnerTests(unittest.TestCase):
    def test_worker_partition_keeps_each_test_once(self):
        first_type = type('First', (unittest.TestCase,), {'__module__': 'test_arm_angles'})
        second_type = type('Second', (unittest.TestCase,), {'__module__': 'test_continuous_managed'})
        third_type = type('Third', (unittest.TestCase,), {'__module__': 'test_managed_client'})
        fourth_type = type('Fourth', (unittest.TestCase,), {'__module__': 'test_control'})
        first, second, third, fourth = first_type(), second_type(), third_type(), fourth_type()
        suite = unittest.TestSuite([unittest.TestSuite([first, second]), unittest.TestSuite([third, fourth])])
        workers = [list(test_core.partition(suite, worker)) for worker in range(4)]
        self.assertTrue(all(workers))
        self.assertCountEqual([item for worker in workers for item in worker], [first, second, third, fourth])

    def test_connection_partition_keeps_each_test_once(self):
        cases = [type('Connection{}'.format(index), (unittest.TestCase,), {})() for index in range(11)]
        suite = unittest.TestSuite([unittest.TestSuite(cases[:4]), unittest.TestSuite(cases[4:])])
        workers = [list(test_connections.partition(suite, worker)) for worker in range(3)]
        self.assertTrue(all(workers))
        self.assertCountEqual([item for worker in workers for item in worker], cases)


if __name__ == '__main__':
    unittest.main()

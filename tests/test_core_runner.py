"""The core runner assigns every test to exactly one worker."""
import unittest

from scripts import test_core


class CoreRunnerTests(unittest.TestCase):
    def test_worker_partition_keeps_each_test_once(self):
        cases = [unittest.FunctionTestCase(lambda: None) for _ in range(test_core.WORKERS * 2 + 1)]
        suite = unittest.TestSuite([unittest.TestSuite(cases[:3]), unittest.TestSuite(cases[3:])])
        workers = [list(test_core.partition(suite, worker)) for worker in range(test_core.WORKERS)]
        self.assertTrue(all(workers))
        self.assertCountEqual([item for worker in workers for item in worker], cases)


if __name__ == '__main__':
    unittest.main()

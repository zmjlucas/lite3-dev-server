"""Run exactly 389 core tests within a five-second process budget."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEST_COUNT = 389
TIME_LIMIT = 5.0
FIRST_WORKER = frozenset(('test_async_managed_client', 'test_arm_angles', 'test_camera_sessions',
                          'test_camera_frames'))
FIRST_WORKER_CASES = frozenset((
    'test_continuous_managed.ContinuousManagedTests.test_holding_keeps_one_lease_across_actions_until_disabled',
))
SECOND_WORKER = frozenset(('test_managed_client', 'test_continuous_managed'))
THIRD_WORKER_CASES = frozenset((
    'test_continuous_managed.ContinuousManagedTests.test_held_policy_stop_waits_for_fresh_stationary_feedback',
))
FOURTH_WORKER = frozenset(('test_deployed_dependencies', 'test_diagnostics', 'test_rich_logging',
                           'test_stall', 'test_version_compatibility'))


def partition(suite, worker):
    """Yield each discovered test for exactly one isolated worker."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from partition(item, worker)
        else:
            module = item.__class__.__module__.rsplit('.', 1)[-1]
            owner = (3 if module in FOURTH_WORKER else
                     0 if module in FIRST_WORKER or item.id() in FIRST_WORKER_CASES else
                     1 if module in SECOND_WORKER and item.id() not in THIRD_WORKER_CASES else 2)
            if owner == worker:
                yield item


def main():
    if sys.argv[1:] in (['--worker'], ['--worker', '0'], ['--worker', '1'], ['--worker', '2'], ['--worker', '3']):
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / 'src'))
        suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
        count = suite.countTestCases()
        if count != TEST_COUNT:
            print('FAIL: expected {} core tests, found {}'.format(TEST_COUNT, count), flush=True)
            return 1
        if len(sys.argv) == 3:
            suite = unittest.TestSuite(partition(suite, int(sys.argv[2])))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if result.skipped:
            print('FAIL: core tests must run without skips', flush=True)
        return int(not result.wasSuccessful() or bool(result.skipped) or bool(result.expectedFailures))

    started = time.monotonic()
    with ExitStack() as stack:
        outputs = [stack.enter_context(tempfile.TemporaryFile(mode='w+t', encoding='utf-8')) for _ in range(4)]
        workers = [subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(index)],
                                    cwd=str(ROOT), stdout=output, stderr=subprocess.STDOUT)
                   for index, output in enumerate(outputs)]
        timed_out = False
        try:
            for worker in workers:
                worker.wait(timeout=max(0, TIME_LIMIT - (time.monotonic() - started)))
        except subprocess.TimeoutExpired:
            timed_out = True
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
            for worker in workers:
                worker.wait()
        for output in outputs:
            output.seek(0)
            sys.stdout.write(output.read())
        if timed_out:
            print('FAIL: core tests exceeded {:.1f}s'.format(TIME_LIMIT), flush=True)
            return 1
    elapsed = time.monotonic() - started
    print('Core test process: {:.3f}s / {:.1f}s'.format(elapsed, TIME_LIMIT), flush=True)
    return int(any(worker.returncode for worker in workers) or elapsed >= TIME_LIMIT)


if __name__ == '__main__':
    sys.exit(main())

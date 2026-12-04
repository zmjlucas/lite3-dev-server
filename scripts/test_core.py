"""Run the core tests within a five-second process budget."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEST_COUNT = 279
TIME_LIMIT = 5.0
WORKER_COUNT = 4
FIRST_WORKER = frozenset(('test_async_managed_client', 'test_arm_angles', 'test_camera_sessions',
                          'test_camera_frames'))
SECOND_WORKER = frozenset(('test_continuous_managed',))
THIRD_WORKER = frozenset(('test_managed_client', 'test_diagnostics'))


def partition(suite, worker):
    """Yield each discovered test for exactly one isolated worker."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from partition(item, worker)
        else:
            module = item.__class__.__module__.rsplit('.', 1)[-1]
            owner = (0 if module in FIRST_WORKER else 1 if module in SECOND_WORKER
                     else 2 if module in THIRD_WORKER else 3)
            if owner == worker:
                yield item


def main():
    if sys.argv[1:2] == ['--worker']:
        if len(sys.argv) < 5 or sys.argv[2] not in map(str, range(WORKER_COUNT)) or not sys.argv[3].isdigit():
            print('FAIL: invalid core test worker', flush=True)
            return 1
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / 'src'))
        sys.path.insert(0, str(ROOT / 'tests'))
        suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[4:])
        count = suite.countTestCases()
        expected = int(sys.argv[3])
        if count != expected:
            print('FAIL: expected {} worker tests, found {}'.format(expected, count), flush=True)
            return 1
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if result.skipped:
            print('FAIL: core tests must run without skips', flush=True)
        return int(not result.wasSuccessful() or not result.testsRun or bool(result.skipped)
                   or bool(result.expectedFailures))

    if sys.argv[1:] == ['--coordinator']:
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / 'src'))
        loader = unittest.TestLoader()
        suite = loader.discover(str(ROOT / 'tests'))
        if loader.errors:
            print('\n'.join(loader.errors), flush=True)
            return 1
        count = suite.countTestCases()
        if count != TEST_COUNT:
            print('FAIL: expected {} core tests, found {}'.format(TEST_COUNT, count), flush=True)
            return 1
        shards = [list(partition(suite, worker)) for worker in range(WORKER_COUNT)]
        if any(not shard for shard in shards):
            print('FAIL: a core test worker has no tests', flush=True)
            return 1
        if sys.platform.startswith('linux') and threading.active_count() == 1:
            sys.stdout.flush()
            sys.stderr.flush()
            children = []
            try:
                for shard in shards:
                    pid = os.fork()
                    if pid == 0:
                        result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(shard))
                        failed = (not result.wasSuccessful() or not result.testsRun or bool(result.skipped)
                                  or bool(result.expectedFailures))
                        return int(failed)
                    children.append(pid)
            except OSError as error:
                print('FAIL: could not start core test worker: {}'.format(error), flush=True)
                for pid in children:
                    os.waitpid(pid, 0)
                return 1
            statuses = [os.waitpid(pid, 0)[1] for pid in children]
            return int(any(not os.WIFEXITED(status) or os.WEXITSTATUS(status) for status in statuses))
        workers = [subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
                                     str(index), str(len(shards[index]))] +
                                    sorted({test.__class__.__module__ for test in shards[index]}),
                                    cwd=str(ROOT)) for index in range(WORKER_COUNT)]
        for worker in workers:
            worker.wait()
        return int(any(worker.returncode for worker in workers))

    started = time.monotonic()
    worker = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--coordinator'],
                              cwd=str(ROOT), start_new_session=os.name != 'nt')
    try:
        code = worker.wait(timeout=max(0, TIME_LIMIT - (time.monotonic() - started)))
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(worker.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        else:
            os.killpg(worker.pid, signal.SIGKILL)
        worker.wait(timeout=2)
        print('FAIL: core tests interrupted or exceeded {:.1f}s'.format(TIME_LIMIT), flush=True)
        return 1
    elapsed = time.monotonic() - started
    print('Core test process: {:.3f}s / {:.1f}s'.format(elapsed, TIME_LIMIT), flush=True)
    return int(code != 0 or elapsed >= TIME_LIMIT)


if __name__ == '__main__':
    sys.exit(main())

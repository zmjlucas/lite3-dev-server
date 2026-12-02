"""Run exactly 122 core tests within a five-second process budget."""
from pathlib import Path
import subprocess
import sys
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEST_COUNT = 122
TIME_LIMIT = 5.0


def main():
    if sys.argv[1:] == ['--worker']:
        sys.path.insert(0, str(ROOT))
        suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
        count = suite.countTestCases()
        if count != TEST_COUNT:
            print('FAIL: expected {} core tests, found {}'.format(TEST_COUNT, count), flush=True)
            return 1
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if result.skipped:
            print('FAIL: core tests must run without skips', flush=True)
        return int(not result.wasSuccessful() or bool(result.skipped) or bool(result.expectedFailures))

    started = time.monotonic()
    try:
        result = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--worker'],
                                cwd=str(ROOT), timeout=TIME_LIMIT)
    except subprocess.TimeoutExpired:
        print('FAIL: core tests exceeded {:.1f}s'.format(TIME_LIMIT), flush=True)
        return 1
    elapsed = time.monotonic() - started
    print('Core test process: {:.3f}s / {:.1f}s'.format(elapsed, TIME_LIMIT), flush=True)
    return result.returncode or int(elapsed >= TIME_LIMIT)


if __name__ == '__main__':
    sys.exit(main())

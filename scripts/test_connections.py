"""Run the CI connection suite in a bounded process with child cleanup."""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TIME_LIMIT = 5.0
SHARD_COUNT = 2


def partition(suite, shard):
    """Yield each discovered test for exactly one connection shard."""
    pending = [suite]
    index = 0
    while pending:
        item = pending.pop()
        if isinstance(item, unittest.TestSuite):
            pending.extend(reversed(list(item)))
        else:
            if (index + index // SHARD_COUNT) % SHARD_COUNT == shard:
                yield item
            index += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--shard', type=int, choices=range(SHARD_COUNT))
    args = parser.parse_args()
    if not args.worker and args.shard is not None:
        parser.error('--shard is for internal workers')
    if args.worker:
        if os.name == 'nt':
            # CTRL_BREAK reaches launcher process groups through this console.
            # Hosted Actions workers can start without an attached console.
            import ctypes
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            if not kernel32.GetConsoleCP() and not kernel32.AllocConsole():
                raise ctypes.WinError(ctypes.get_last_error())
        if args.shard is None:
            workers = []
            failed = False
            try:
                for shard in range(SHARD_COUNT):
                    workers.append(subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()),
                                                     '--worker', '--shard', str(shard)], cwd=str(ROOT)))
            except OSError as error:
                print('FAIL: could not start connection test worker: {}'.format(error), flush=True)
                failed = True
            for worker in workers:
                worker.wait()
            return int(failed or any(worker.returncode for worker in workers))
        sys.path.insert(0, str(ROOT / 'src'))
        suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests' / 'connection'))
        suite = unittest.TestSuite(partition(suite, args.shard))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return int(not result.wasSuccessful() or not result.testsRun or bool(result.skipped)
                   or bool(result.expectedFailures))

    started = time.monotonic()
    worker = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--worker'],
                              cwd=str(ROOT), start_new_session=os.name != 'nt')
    try:
        code = worker.wait(timeout=max(0, TIME_LIMIT - (time.monotonic() - started)))
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        # Include launcher, OpenSSH, and ProxyJump children in deadline cleanup.
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(worker.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        else:
            os.killpg(worker.pid, signal.SIGKILL)
        worker.wait(timeout=2)
        print('FAIL: connection tests interrupted or exceeded {:.1f}s'.format(TIME_LIMIT), flush=True)
        return 1
    elapsed = time.monotonic() - started
    print('Connection test process: {:.3f}s / {:.1f}s'.format(elapsed, TIME_LIMIT), flush=True)
    return int(code != 0 or elapsed >= TIME_LIMIT)


if __name__ == '__main__':
    sys.exit(main())

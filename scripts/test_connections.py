"""Run the CI connection suite in a bounded process with child cleanup."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TIME_LIMIT = 60.0


def main():
    if sys.argv[1:] == ['--worker']:
        if os.name == 'nt':
            # CTRL_BREAK reaches launcher process groups through this console.
            # Hosted Actions workers can start without an attached console.
            import ctypes
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            if not kernel32.GetConsoleCP() and not kernel32.AllocConsole():
                raise ctypes.WinError(ctypes.get_last_error())
        sys.path.insert(0, str(ROOT / 'src'))
        suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests' / 'connection'))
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

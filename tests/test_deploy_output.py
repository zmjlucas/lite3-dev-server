"""Check deploy output while an SSH-like child uses the terminal."""
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time
import unittest


CHILD = r'''
import os
import termios
import tty

settings = termios.tcgetattr(0)
try:
    if os.environ['DEPLOY_TEST_RAW'] == '1':
        tty.setraw(0)
    else:
        tty.setcbreak(0)
    os.write(1, b'Service restart failed\r\nListeners on port 8080:\r\n'
             b'Restarted lite3-dev-server.service (PID 42). HTTP ready on port 8080: '
             b'environment=dist, mode=hardware, build=sha256:1234\r\n'
             b'[sudo] password: ')
    os.read(0, 1)
    os.write(1, b'\r')
    os.read(0, 1)
    os.write(1, b'\nAfter prompt\r\n')
    os.read(0, 1)
finally:
    termios.tcsetattr(0, termios.TCSANOW, settings)
'''
DRIVER = r'''
import os
import sys
from lite3.tools.deploy import stream_launcher

stream_launcher([sys.executable, '-u', '-c', os.environ['DEPLOY_TEST_CHILD']], os.environ.copy())
'''
WINDOWS_DRIVER = r'''
import os
import sys
from lite3.tools import deploy

sys.stdout.reconfigure(newline='\r\n')
deploy.os.name = 'nt'
deploy.stream_launcher([sys.executable, '-u', '-c', os.environ['DEPLOY_TEST_CHILD']], os.environ.copy())
'''
WINDOWS_CHILD = r'''
import os
import sys

os.write(1, b'Service restart failed\r')
sys.stdin.buffer.read(1)
os.write(1, b'\nListeners on port 8080:\r\n')
'''


class DeployOutputTests(unittest.TestCase):
    def test_windows_crlf_split_across_reads_keeps_one_newline(self):
        root = Path(__file__).resolve().parents[1]
        for encoding in ('utf-8', 'utf-16-le', 'utf-8-sig'):
            with self.subTest(encoding=encoding):
                env = dict(os.environ, NO_COLOR='1', PYTHONPATH=str(root / 'src'),
                           DEPLOY_TEST_CHILD=WINDOWS_CHILD, PYTHONIOENCODING=encoding)
                process = subprocess.Popen([sys.executable, '-B', '-c', WINDOWS_DRIVER], cwd=str(root), env=env,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                output = bytearray()
                first_line = threading.Event()

                def read_output():
                    while True:
                        chunk = os.read(process.stdout.fileno(), 4096)
                        if not chunk:
                            return
                        output.extend(chunk)
                        if '[info] Service restart failed\r'.encode(encoding) in output:
                            first_line.set()

                reader = threading.Thread(target=read_output, daemon=True)
                reader.start()
                try:
                    self.assertTrue(first_line.wait(3), 'The child output did not arrive')
                    process.stdin.write(b'x')
                    process.stdin.flush()
                    self.assertEqual(process.wait(timeout=3), 0, process.stderr.read().decode(encoding, 'replace'))
                    reader.join(1)
                    self.assertFalse(reader.is_alive())
                    expected = '[info] Service restart failed\r\n[info] Listeners on port 8080:\r\n'
                    self.assertEqual(bytes(output), expected.encode(encoding))
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    reader.join(1)
                    process.stdin.close()
                    process.stdout.close()
                    process.stderr.close()

    def test_terminal_lines_and_prompt_remain_aligned(self):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, NO_COLOR='1', PYTHONPATH=str(root / 'src'),
                   DEPLOY_TEST_CHILD="print('Service restart failed')\nprint('Listeners on port 8080:')")
        result = subprocess.run([sys.executable, '-B', '-c', DRIVER], cwd=str(root), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '[info] Service restart failed\n[info] Listeners on port 8080:\n')

        if os.name != 'posix':
            return
        import pty

        for raw in ('0', '1'):
            with self.subTest(raw_terminal=raw == '1'):
                master, slave = pty.openpty()
                env.update(DEPLOY_TEST_CHILD=CHILD, DEPLOY_TEST_RAW=raw)
                process = subprocess.Popen([sys.executable, '-B', '-c', DRIVER], cwd=str(root), env=env,
                                           stdin=slave, stdout=slave, stderr=slave)
                os.close(slave)
                output = bytearray()
                try:
                    for marker in (b'[sudo] password: ', b'[sudo] password: \r', b'After prompt'):
                        deadline = time.monotonic() + 3
                        while (marker not in output or
                               (marker == b'After prompt' and not output.endswith(b'\n'))):
                            if time.monotonic() >= deadline:
                                break
                            ready, _, _ = select.select([master], [], [], 0.1)
                            if ready:
                                chunk = os.read(master, 65536)
                                if not chunk:
                                    break
                                output.extend(chunk)
                            elif process.poll() is not None:
                                break
                        self.assertIn(marker, output)
                        os.write(master, b'\n')
                    self.assertEqual(process.wait(timeout=2), 0, output.decode('utf-8', 'replace'))
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    os.close(master)

                self.assertIn(b'[info] Service restart failed\r\n'
                              b'[info] Listeners on port 8080:\r\n', output)
                self.assertIn(b'HTTP ready on port 8080:\r\n'
                              b'       environment=dist\r\n'
                              b'       mode=hardware\r\n'
                              b'       build=sha256:1234\r\n', output)
                if raw == '1':
                    self.assertIn(b'[info] [sudo] password: \r\n[info] After prompt\r\n', output)


if __name__ == '__main__':
    unittest.main()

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
from lite3.tools.deploy import configure_deploy_logging, stream_launcher

configure_deploy_logging()
stream_launcher([sys.executable, '-u', '-c', os.environ['DEPLOY_TEST_CHILD']], os.environ.copy())
'''
DIRECT_DRIVER = r'''
import os
import sys
from lite3.tools._deploy_output import configure_deploy_logging, run_with_logged_stderr
from unittest.mock import patch

configure_deploy_logging()
with patch('lite3.tools._deploy_output.locale.getpreferredencoding', return_value=os.environ['DEPLOY_TEST_LOCALE']):
    run_with_logged_stderr([sys.executable, '-u', '-c', os.environ['DEPLOY_TEST_CHILD']],
                           env=os.environ.copy(), check=True)
'''
WINDOWS_DRIVER = r'''
import os
import sys
from lite3.tools import deploy

sys.stdout.reconfigure(newline='\r\n')
deploy.os.name = 'nt'
deploy.configure_deploy_logging()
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
    def test_success_and_error_logs_work_on_legacy_encoded_streams(self):
        root = Path(__file__).resolve().parents[1]
        source = ("from lite3.tools._deploy_output import LOG, configure_deploy_logging\n"
                  "configure_deploy_logging()\n"
                  "LOG.info('✔ Deployment succeeded.', extra={'rich_style': 'green'})\n"
                  "LOG.error('❌ Deployment failed.')\n")
        for encoding in ('cp1252', 'ascii'):
            with self.subTest(encoding=encoding):
                env = dict(os.environ, NO_COLOR='1', PYTHONPATH=str(root / 'src'), PYTHONIOENCODING=encoding)
                result = subprocess.run([sys.executable, '-B', '-c', source], cwd=str(root), env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.assertEqual(result.returncode, 0, result.stderr.decode(encoding, 'replace'))
                self.assertIn('Deployment succeeded.', result.stdout.decode(encoding))
                self.assertIn('Deployment failed.', result.stderr.decode(encoding))

    def test_child_stderr_keeps_prompt_visible_and_formats_failure(self):
        root = Path(__file__).resolve().parents[1]
        child = ("import sys\nsys.stderr.write('Password: ')\nsys.stderr.flush()\n"
                 "sys.stdin.readline()\nsys.stderr.write('\\nAccess denied: Café\\n')\nsys.stderr.flush()\n")
        native_child = ("import os,sys\nos.write(2, b'Password: ')\nsys.stdin.readline()\n"
                        "os.write(2, '\\nAccess denied: Café\\n'.encode('utf-8'))\n")
        cp932_child = ("import os,sys,time\nos.write(2, b'Password: ')\nsys.stdin.readline()\n"
                       "os.write(2, b'\\nAccess denied: \\x82')\ntime.sleep(0.05)\nos.write(2, b'\\xa0\\n')\n")
        cases = ((DRIVER, 'utf-8', child, 'utf-8', 'Café'),
                 (DIRECT_DRIVER, 'cp1252', child, 'cp1252', 'Café'),
                 (DIRECT_DRIVER, 'cp1252', native_child, 'cp1252', 'Café'),
                 (DIRECT_DRIVER, 'cp932', cp932_child, 'cp932', 'あ'),
                 (DIRECT_DRIVER, 'utf-16-le', child, 'utf-8', 'Café'))
        for driver, encoding, output_child, locale, expected in cases:
            with self.subTest(driver=driver, encoding=encoding, locale=locale):
                env = dict(os.environ, NO_COLOR='1', PYTHONPATH=str(root / 'src'),
                           DEPLOY_TEST_CHILD=output_child, PYTHONIOENCODING=encoding, DEPLOY_TEST_LOCALE=locale)
                process = subprocess.Popen([sys.executable, '-B', '-c', driver], cwd=str(root), env=env,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                output, ready = bytearray(), threading.Event()

                def read_output():
                    while True:
                        chunk = os.read(process.stderr.fileno(), 4096)
                        if not chunk:
                            return
                        output.extend(chunk)
                        if 'Password: ' in output.decode(encoding, 'ignore'):
                            ready.set()

                reader = threading.Thread(target=read_output, daemon=True)
                reader.start()
                try:
                    self.assertTrue(ready.wait(3), 'The child prompt did not arrive')
                    process.stdin.write(b'\n')
                    process.stdin.flush()
                    self.assertEqual(process.wait(timeout=3), 0)
                    reader.join(1)
                    rendered = output.decode(encoding, 'replace')
                    self.assertRegex(rendered, r'INFO\s+lite3\.deploy: Password: ')
                    self.assertRegex(rendered, r'ERROR\s+lite3\.deploy: Access denied: ' + expected)
                    self.assertEqual(process.stdout.read(), b'')
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    reader.join(1)
                    process.stdin.close()
                    process.stdout.close()
                    process.stderr.close()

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
                        if 'Service restart failed\r' in output.decode(encoding, 'ignore'):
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
                    rendered = bytes(output).decode(encoding)
                    prefix = r'\d\d:\d\d:\d\d INFO\s+lite3\.deploy: '
                    self.assertRegex(rendered, '^' + prefix + r'Service restart failed\r\n' +
                                     prefix + r'Listeners on port 8080:\r\n$')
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
        prefix = r'\d\d:\d\d:\d\d INFO\s+lite3\.deploy: '
        self.assertRegex(result.stdout, '^' + prefix + r'Service restart failed\n' +
                         prefix + r'Listeners on port 8080:\n$')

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

                rendered = output.decode('utf-8', 'replace')
                self.assertRegex(rendered, prefix + r'Service restart failed\r\n' +
                                 prefix + r'Listeners on port 8080:\r\n')
                self.assertRegex(rendered, r'HTTP ready on port 8080: *\r\n +environment=dist *\r\n'
                                 r' +mode=hardware *\r\n +build=sha256:1234 *\r\n')
                if raw == '1':
                    self.assertRegex(rendered, r'\[sudo\] password: \r\n' + prefix + r'After prompt\r\n')


if __name__ == '__main__':
    unittest.main()

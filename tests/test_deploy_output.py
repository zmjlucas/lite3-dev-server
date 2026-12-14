"""Check deploy output while an SSH-like child uses the terminal."""
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

DRIVER = r'''
import os
import sys
from lite3.tools.deploy import configure_deploy_logging, stream_launcher

configure_deploy_logging()
stream_launcher([sys.executable, '-u', '-c', os.environ['DEPLOY_TEST_CHILD']], os.environ.copy())
'''


class DeployOutputTests(unittest.TestCase):
    def test_child_stderr_keeps_prompt_visible_and_formats_failure(self):
        root = Path(__file__).resolve().parents[1]
        child = ("import sys\nsys.stderr.write('Password: ')\nsys.stderr.flush()\n"
                 "sys.stdin.readline()\nsys.stderr.write('\\nAccess denied: Café\\n')\nsys.stderr.flush()\n")

        env = dict(os.environ, NO_COLOR='1', PYTHONPATH=str(root / 'src'),
                   DEPLOY_TEST_CHILD=child, PYTHONIOENCODING='utf-8')
        process = subprocess.Popen([sys.executable, '-B', '-c', DRIVER], cwd=str(root), env=env,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output, ready = bytearray(), threading.Event()

        def read_output():
            while True:
                chunk = os.read(process.stderr.fileno(), 4096)
                if not chunk:
                    return
                output.extend(chunk)
                if 'Password: ' in output.decode('utf-8', 'ignore'):
                    ready.set()

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            self.assertTrue(ready.wait(3), 'The child prompt did not arrive')
            process.stdin.write(b'\n')
            process.stdin.flush()
            self.assertEqual(process.wait(timeout=3), 0)
            reader.join(1)
            rendered = output.decode('utf-8', 'replace')
            self.assertRegex(rendered, r'INFO\s+lite3\.deploy: Password: ')
            self.assertRegex(rendered, r'ERROR\s+lite3\.deploy: Access denied: Café')
            self.assertEqual(process.stdout.read(), b'')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(1)
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()

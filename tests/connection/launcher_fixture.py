"""Run the real launcher with an isolated SSH configuration and native client."""
import os
from pathlib import Path
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[2]


class LauncherProcess:
    def __init__(self, network, *, jump=False, port=None, ready=True, remote_port=None):
        if port is None:
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
        self.port = port
        self.url = 'http://127.0.0.1:{}'.format(port)
        self.stderr = tempfile.TemporaryFile(mode='w+t', encoding='utf-8')
        self.stdout = []
        self.lines = queue.Queue()
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
        if os.name == 'nt':
            ssh_dir = Path(os.environ['WINDIR']) / 'System32' / 'OpenSSH'
            if not (ssh_dir / 'ssh.exe').is_file():
                raise RuntimeError('Native Windows OpenSSH is required')
            env['PATH'] = str(ssh_dir) + os.pathsep + env.get('PATH', '')
        elif shutil.which('ssh') is None:
            raise RuntimeError('OpenSSH is required')
        # A closed proxy port catches accidental proxy use in launcher probes.
        env.update(http_proxy='http://127.0.0.1:1', HTTP_PROXY='http://127.0.0.1:1', no_proxy='', NO_PROXY='')
        bootstrap = ('import sys; from lite3.tools import launcher; '
                     'from lite3.connection import tunnel; tunnel.SSH_OPTIONS += ["-F", sys.argv[1]]; '
                     'sys.exit(launcher.main(sys.argv[2:]))')
        command = [sys.executable, '-B', '-c', bootstrap, str(network.config),
                   'view', 'lite3-ci-target', '--existing-only', '--url-only',
                   '--local-port', str(port), '--remote-port', str(remote_port or network.port),
                   '--wait-timeout', '1']
        command += ['--jump', 'lite3-ci-gateway'] if jump else ['--direct']
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=self.stderr,
                                        text=True, env=env, creationflags=(
                                            subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0))

        def collect():
            for line in self.process.stdout:
                self.stdout.append(line)
                self.lines.put(line.strip())
            self.lines.put(None)

        self.reader = threading.Thread(target=collect, daemon=True)
        self.reader.start()
        if ready:
            try:
                line = self.lines.get(timeout=2)
                if line != self.url + '/':
                    raise AssertionError('Launcher failed readiness: {}\n{}'.format(line, self.errors()))
            except BaseException:
                self.close()
                raise

    def errors(self):
        self.stderr.seek(0)
        return self.stderr.read()

    def output(self):
        self.reader.join(1)
        return ''.join(self.stdout)

    def close(self):
        if self.stderr.closed:
            return
        try:
            if self.process.poll() is None:
                try:
                    self.process.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGTERM)
                    self.process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
                    else:
                        self.process.kill()
                    self.process.wait(timeout=1)
                    raise AssertionError('Launcher did not close its SSH session')
        finally:
            self.reader.join(1)
            # A live reader owns the pipe lock. Never wait for it in close().
            if not self.reader.is_alive():
                self.process.stdout.close()
            self.stderr.close()

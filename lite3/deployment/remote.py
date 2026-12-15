"""Send maintenance commands to the perception host with native OpenSSH."""
import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
from typing import Optional
import zlib

from lite3.connection import Profile
from lite3.connection.askpass import ssh_environment
from lite3.connection.tunnel import resolve_jump, ssh_options


BUNDLE_ROOT = Path(__file__).resolve().parents[2]
REMOTE_SCRIPTS = Path(__file__).resolve().parent / "remote_helpers"


def quoted_command(arguments):
    return " ".join(shlex.quote(str(argument)) for argument in arguments)


def remote_source(name):
    return (REMOTE_SCRIPTS / name).read_text(encoding="utf-8")


def remote_shell(name, *arguments):
    return quoted_command(["bash", "-lc", remote_source(name), "lite3-dev-server", *arguments])


def ros_script(args):
    return remote_shell("view_ros.sh", args.remote_port, args.ros_setup or "",
                        remote_source("check_camera_port.py"))


def doctor_script(port):
    package = BUNDLE_ROOT / 'lite3'
    module_paths = (
        ('lite3', package / '__init__.py', True),
        ('lite3.provenance', package / 'provenance.py', False),
        ('lite3.bundle', package / 'bundle.py', False),
        ('lite3.server', package / 'server' / '__init__.py', True),
        ('lite3.server.runtime_info', package / 'server' / 'runtime_info.py', False),
        ('lite3.server.camera', package / 'server' / 'camera' / '__init__.py', True),
        ('lite3.server.camera.wide_angle', package / 'server' / 'camera' / 'wide_angle.py', False),
        ('lite3.server.camera.sources', package / 'server' / 'camera' / 'sources.py', False),
    )
    payload = {'modules': [{'name': name, 'source': path.read_text(encoding='utf-8'), 'package': is_package}
                           for name, path, is_package in module_paths],
               'options': {'remote_port': port}}
    sources = [remote_source('camera_doctor.py'), remote_source('diagnose_ros.sh'),
               remote_source('probe_python_module.py'), json.dumps(payload)]
    packed = base64.b64encode(zlib.compress(json.dumps(sources).encode('utf-8'))).decode('ascii')
    # Keep Windows CreateProcess command lines below 32,767 characters. The
    # standard-library bootstrap runs the same trusted sources entirely in memory.
    bootstrap = ("import base64,json,sys,zlib; "
                 "sources=json.loads(zlib.decompress(base64.b64decode(sys.argv[1]))); "
                 "sys.argv=['-c']+sources[1:]; exec(compile(sources[0], '<doctor>', 'exec'))")
    return remote_shell('run_doctor.sh', bootstrap, packed)


class Remote:
    """Keep the chosen SSH route fixed for one service operation."""

    def __init__(self, profile: Profile, password: Optional[str] = None):
        self.target = profile.target
        self.jump = resolve_jump(profile.target, profile.gateway, profile.direct)
        self.password = password

    def run(self, command, *, privileged=False):
        """Use the normal terminal for interactive CLI credentials."""
        terminal = privileged and self.password is None
        secret = self.password + '\n' if privileged and self.password is not None else None
        outcome = subprocess.run(command, input=secret, text=True, encoding='utf-8', errors='replace',
                                 env=ssh_environment(self.password),
                                 stdout=None if terminal else subprocess.PIPE,
                                 stderr=None if self.password is None else subprocess.PIPE)
        if outcome.returncode:
            detail = outcome.stderr or outcome.stdout or '{} exited with status {}'.format(command[0], outcome.returncode)
            raise RuntimeError(detail.strip())
        return (outcome.stdout or '').strip()

    def ssh(self, command, *, privileged=False):
        tty = ['-tt'] if privileged and self.password is None else ['-T']
        return self.run(['ssh', *ssh_options(self.jump), *tty, self.target, command], privileged=privileged)

    def upload(self, path: Path):
        self.ssh(remote_shell('prepare_deploy.sh'))
        self.run(['scp', *ssh_options(self.jump), str(path), self.target + ':lite3-dev-server/'])

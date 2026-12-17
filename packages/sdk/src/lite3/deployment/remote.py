"""Send maintenance commands to the perception host with native OpenSSH."""
import base64
import json
from pathlib import Path
import shlex
import subprocess
from argparse import Namespace
from typing import Iterable, List, Optional
import zlib

from zipfile import ZipFile
from lite3.protocol.common import PROTOCOL_VERSION
from lite3.bundle import source_path
from lite3.provenance import checkout_root
from .payload import embedded_payload
from lite3.connection import Profile
from lite3.connection.askpass import host_key_help, ssh_environment
from lite3.connection.tunnel import resolve_jump, ssh_options


BUNDLE_ROOT = checkout_root(Path(__file__).resolve().parents[1])
REMOTE_SCRIPTS = Path(__file__).resolve().parent / "remote_helpers"


def quoted_command(arguments: Iterable[object]) -> str:
    return " ".join(shlex.quote(str(argument)) for argument in arguments)


def remote_source(name: str) -> str:
    return (REMOTE_SCRIPTS / name).read_text(encoding="utf-8")


def remote_shell(name: str, *arguments: object) -> str:
    return quoted_command(["bash", "-lc", remote_source(name), "lite3", *arguments])


def ros_script(args: Namespace) -> str:
    return remote_shell("view_ros.sh", args.remote_port, args.ros_setup or "",
                        remote_source("check_camera_port.py"))


def doctor_script(port: int) -> str:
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
    modules = []
    embedded = embedded_payload()
    for name, path, is_package in module_paths:
        relative = path.relative_to(BUNDLE_ROOT).as_posix()
        if embedded.is_file():
            with ZipFile(embedded) as archive:
                text = archive.read(relative).decode('utf-8')
        else:
            text = source_path(BUNDLE_ROOT, relative).read_text(encoding='utf-8')
        modules.append({'name': name, 'source': text, 'package': is_package})
    payload = {'modules': modules, 'control_protocol': PROTOCOL_VERSION, 'options': {'remote_port': port}}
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

    def __init__(self, profile: Profile, password: Optional[str] = None, *, interactive: bool = True):
        self.target = profile.target
        self.jump = resolve_jump(profile.target, profile.gateway, profile.direct)
        self.password = password
        self.interactive = interactive and password is None

    def run(self, command: List[str], *, privileged: bool = False) -> str:
        """Use the normal terminal for interactive CLI credentials."""
        terminal = privileged and self.interactive
        secret = self.password + '\n' if privileged and self.password is not None else None
        if not self.interactive and self.password is None:
            command = [command[0], '-o', 'BatchMode=yes', *command[1:]]
        outcome = subprocess.run(command, input=secret, stdin=None if self.interactive or secret else subprocess.DEVNULL,
                                 text=True, encoding='utf-8', errors='replace',
                                 creationflags=0 if self.interactive else getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                 env=ssh_environment(self.password),
                                 stdout=None if terminal else subprocess.PIPE,
                                 stderr=None if self.interactive else subprocess.PIPE)
        if outcome.returncode:
            detail = outcome.stderr or outcome.stdout or '{} exited with status {}'.format(command[0], outcome.returncode)
            if outcome.returncode == 255 or 'host key verification failed' in detail.lower():
                detail = detail.strip() + ' ' + host_key_help(self.target, self.jump)
            raise RuntimeError(detail.strip())
        return (outcome.stdout or '').strip()

    def ssh(self, command: str, *, privileged: bool = False) -> str:
        tty = ['-tt'] if privileged and self.interactive else ['-T']
        return self.run(['ssh', *ssh_options(self.jump), *tty, self.target, command], privileged=privileged)

    def upload(self, path: Path) -> None:
        self.ssh(remote_shell('prepare_deploy.sh'))
        self.run(['scp', *ssh_options(self.jump), str(path), self.target + ':lite3/'])

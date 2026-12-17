"""Connect to Lite3, inspect the service or use the device commands."""
import argparse
import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from types import FrameType
from typing import Any, List, NoReturn, Optional
from urllib.parse import urlencode

from lite3._logging import configure_application_logging
from lite3.connection import Connection, tunnel
from lite3.connection.session import LOG
from lite3.deployment.remote import ros_script
from lite3.sdk import DevClientError, Profile, list_profiles, load_profile, save_profile

from . import devices, service


def studio() -> int:
    """Open an installed Studio application."""
    configured = os.environ.get('LITE3_STUDIO')
    binary = configured or shutil.which('lite3-studio')
    if binary:
        subprocess.Popen([binary])
        return 0
    if sys.platform == 'darwin':
        if subprocess.call(['open', '-a', 'Lite3 Studio'], stderr=subprocess.DEVNULL) == 0:
            return 0
    if os.name == 'nt':
        for name in ('LOCALAPPDATA', 'ProgramFiles', 'ProgramFiles(x86)'):
            if name in os.environ:
                for file in ('lite3-studio.exe', 'Lite3 Studio.exe'):
                    executable = Path(os.environ[name]) / 'Lite3 Studio' / file
                    if executable.is_file():
                        subprocess.Popen([str(executable)])
                        return 0
    raise RuntimeError('Install Lite3 Studio for this system or set LITE3_STUDIO to its executable.')


def connect(profile: Profile, args: argparse.Namespace) -> int:
    def interrupt(signum: int, frame: Optional[FrameType]) -> None:
        raise KeyboardInterrupt

    previous = {}
    try:
        for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK'):
            code = getattr(signal, name, None)
            if code is not None:
                previous[code] = signal.signal(code, interrupt)
        if args.ros:
            port = tunnel.free_port(args.local_port)
            jump = tunnel.resolve_jump(profile.target, profile.gateway)
            forward = '127.0.0.1:{}:127.0.0.1:{}'.format(port, profile.port)
            args.remote_port = profile.port
            command = ['ssh', *tunnel.ssh_options(jump), '-tt', '-o', 'ExitOnForwardFailure=yes',
                       '-L', forward, profile.target, ros_script(args)]
            process = subprocess.Popen(command, stdout=sys.stderr)
            try:
                url = 'http://127.0.0.1:{}/'.format(port)
                if args.topic:
                    url += 'stream_viewer?' + urlencode({'topic': args.topic, 'type': 'mjpeg'})
                print(json.dumps(dict(ok=True, result=dict(url=url))) if args.json else url, flush=True)
                return process.wait()
            finally:
                tunnel.stop(process)
        with Connection.open(profile, local_port=args.local_port, timeout=args.wait_timeout) as connection:
            if not connection.owns_tunnel:
                connection.verify(args.wait_timeout)
            url = connection.url + '/'
            if connection.owns_tunnel:
                LOG.info('✔ Successfully created SSH tunnel at %s', url, extra={'rich_style': 'green'})
                LOG.info('Keep this terminal open. To disconnect, press Ctrl+C.')
            print(json.dumps(dict(ok=True, result=dict(url=url))) if args.json else url, flush=True)
            return connection.wait()
    finally:
        for code, handler in previous.items():
            signal.signal(code, handler)


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(allow_abbrev=False, **kwargs)

    def error(self, message: str) -> NoReturn:
        raise ValueError(message)


def parser() -> Parser:
    from lite3._compatibility import local_release
    root = Parser(prog='lite3', description=__doc__)
    root.add_argument('--version', action='version', version='Lite3 Studio ' + (local_release() or 'unknown'))
    devices.common(root)
    root.set_defaults(profile=None, url=None, json=False, execute=False, timeout=.5,
                      wait_timeout=30., completion_frequency=20.)
    commands = root.add_subparsers(dest='command', required=True)
    startup = commands.add_parser('studio', help='launch the installed Lite3 Studio application')
    profiles = commands.add_parser('profile', help='manage shared connection settings')
    children = profiles.add_subparsers(dest='action', required=True)
    listing = children.add_parser('list')
    show = children.add_parser('show')
    save = children.add_parser('save')
    for child in (show, save):
        child.add_argument('name')
    save.add_argument('--url', default=argparse.SUPPRESS)
    connection = commands.add_parser('connect', help='open a verified connection to an existing service')
    connection.add_argument('--local-port', type=int, default=0)
    connection.add_argument('--wait-timeout', type=float, default=argparse.SUPPRESS)
    connection.add_argument('--url', default=argparse.SUPPRESS)
    connection.add_argument('--ros', action='store_true', help='open the external ROS camera viewer tunnel')
    connection.add_argument('--ros-setup')
    connection.add_argument('--topic')
    maintenance = service.configure(commands)
    for command in [connection, save, *maintenance]:
        if command != save:
            command.add_argument('--profile', default=argparse.SUPPRESS)
        command.add_argument('--host', '--target', help='robot SSH target (default ysc@192.168.1.103)')
        command.add_argument('--remote-port', type=int, help='service port (default 8080)')
        route = command.add_mutually_exclusive_group()
        route.add_argument('--jump', help='SSH jump host')
        route.add_argument('--direct', action='store_true', help='use the direct route')
    for command in [connection, save, listing, profiles, show, startup, *maintenance]:
        command.add_argument('--json', action='store_true', default=argparse.SUPPRESS)
    devices.configure(commands)
    return root


def main(argv: Optional[List[str]] = None) -> int:
    if 'LITE3_ASKPASS_REPLY' in os.environ:
        from lite3.connection.askpass import answer
        return answer()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        result: object
        args = parser().parse_args(argv)
        if args.profile and any(getattr(args, key, None) for key in ('host', 'jump', 'direct', 'remote_port', 'url')):
            raise ValueError('Choose a saved profile or explicit connection settings.')
        if args.command == 'studio':
            studio()
            result = dict(launched=True)
        elif args.command == 'profile' and args.action != 'save':
            result = list_profiles() if args.action == 'list' else load_profile(args.name)
        elif args.command in ('profile', 'deploy', 'service', 'doctor', 'connect'):
            if args.url and args.command not in ('connect', 'profile'):
                raise ValueError('Use --host for SSH maintenance.')
            profile = load_profile(args.profile) if args.profile else Profile(
                name=getattr(args, 'name', 'default'), host=args.host or '192.168.1.103',
                jump=args.jump, direct=args.direct, port=8080 if args.remote_port is None else args.remote_port,
                url=args.url)
            if args.command == 'connect':
                if not (0 <= args.local_port <= 65535 and 0 < args.wait_timeout <= 300):
                    raise ValueError('Check the local port and readiness timeout.')
                configure_application_logging('lite3.launcher', sys.stderr)
                return connect(profile, args)
            if args.command == 'profile':
                save_profile(profile)
                result = profile
            else:
                operation = asyncio.run(service.run(profile, args))
                result = operation
                if not args.json:
                    if operation.output:
                        print(operation.output)
                    if operation.build_id:
                        print('Service build:', operation.build_id)
                    return 0
        else:
            result = asyncio.run(devices.run(args))
        ok = getattr(result, 'phase', None) not in ('failed', 'blocked', 'cancelled')
        print(json.dumps(dict(ok=ok, result=result), default=lambda item: asdict(item) if is_dataclass(item) and not isinstance(item, type) else str(item)))
        return 0 if ok else 1
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError, TypeError, EOFError, DevClientError, subprocess.SubprocessError) as error:
        invalid = isinstance(error, (ValueError, TypeError))
        print(str(error), file=sys.stderr)
        if '--json' in argv or 'connect' not in argv:
            print(json.dumps(dict(ok=False, kind='argument_error' if invalid else 'operation_error', error=str(error))))
        return 2 if invalid else 1


if __name__ == '__main__':
    sys.exit(main())

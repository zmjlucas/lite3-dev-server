"""Connect to Lite3, inspect the service or use the device commands."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from types import FrameType
from typing import List, Optional
from urllib.parse import urlencode

from lite3._logging import configure_application_logging
from lite3.connection import Connection, Profile, load_profile, tunnel
from lite3.connection.session import LOG
from lite3.deployment.remote import ros_script
from . import service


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
                print(url, flush=True)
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
            print(url, flush=True)
            return connection.wait()
    finally:
        for code, handler in previous.items():
            signal.signal(code, handler)


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ('connect', 'deploy', 'doctor', 'service', 'studio', '--help', '-h', '--version'):
        from . import devices
        return devices.main(argv)
    parser = argparse.ArgumentParser(prog='lite3', description=__doc__,
                                     epilog='Use lite3 dog --help or lite3 arm --help for device commands.')
    from lite3._compatibility import local_release
    parser.add_argument('--version', action='version', version='Lite3 ' + (local_release() or 'unknown'))
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('studio', help='launch the installed Lite3 Studio application')
    connection = commands.add_parser('connect', help='open a verified connection to an existing service')
    connection.add_argument('--local-port', type=int, default=0, help='local SSH port, automatic by default')
    connection.add_argument('--wait-timeout', type=float, default=15.)
    connection.add_argument('--url', help='direct HTTP URL or external tunnel')
    connection.add_argument('--ros', action='store_true', help='open the external ROS camera viewer tunnel')
    connection.add_argument('--ros-setup')
    connection.add_argument('--topic')
    for command in [connection, *service.configure(commands)]:
        command.add_argument('--profile', help='saved connection name')
        command.add_argument('--host', '--target', help='robot SSH target (default ysc@192.168.1.103)')
        command.add_argument('--remote-port', type=int, help='service port (default 8080)')
        route = command.add_mutually_exclusive_group()
        route.add_argument('--jump', help='SSH jump host')
        route.add_argument('--direct', action='store_true', help='use the direct route')
    args = parser.parse_args(argv)
    try:
        if args.command == 'studio':
            return studio()
        if args.profile and any((args.host, args.jump, args.direct, args.remote_port, getattr(args, 'url', None))):
            parser.error('Choose a saved profile or explicit connection settings.')
        profile = load_profile(args.profile) if args.profile else Profile(
            host=args.host or '192.168.1.103', jump=args.jump, direct=args.direct,
            port=8080 if args.remote_port is None else args.remote_port, url=getattr(args, 'url', None))
        if args.command == 'connect':
            if not (0 <= args.local_port <= 65535 and 0 < args.wait_timeout <= 300):
                parser.error('Check the local port and readiness timeout.')
            configure_application_logging('lite3.launcher', sys.stderr)
            return connect(profile, args)
        return service.run(profile, args)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError, EOFError, subprocess.SubprocessError) as error:
        print('Lite3 command failed:', error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

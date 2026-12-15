"""Service selection and explicit activation for the command line."""
import argparse
from pathlib import Path
import sys
import tempfile
from typing import List

from lite3.connection import Profile
from lite3.deployment import Service, branch_payload, build_payload, inspect_payload
from lite3.deployment.remote import BUNDLE_ROOT


def configure(commands: 'argparse._SubParsersAction[argparse.ArgumentParser]') -> List[argparse.ArgumentParser]:
    deploy = commands.add_parser('deploy', help='install or upgrade and verify a service')
    sources = deploy.add_mutually_exclusive_group()
    sources.add_argument('--payload', type=Path, help='local Lite3 service ZIP')
    sources.add_argument('--source', default='local', help='local or BRANCH:latest')
    deploy.add_argument('--backend', choices=('realsense', 'none'), default='realsense')
    deploy.add_argument('--control-mode', choices=('disabled', 'readonly', 'hardware'), default='hardware')
    deploy.add_argument('--yes', action='store_true', help='confirm the installation and service restart')
    service = commands.add_parser('service', help='inspect or manage the installed service')
    service.add_argument('action', choices=('inspect', 'status', 'logs', 'restart', 'rollback'))
    service.add_argument('--lines', type=int, default=50, help='number of recent journal entries')
    service.add_argument('--expect-build', help='require this build after restart')
    doctor = commands.add_parser('doctor', help='read host diagnostics')
    return [deploy, service, doctor]


def run(profile: Profile, args: argparse.Namespace) -> int:
    service = Service(profile, progress=lambda event: print(event.message, file=sys.stderr, flush=True),
                      backend=getattr(args, 'backend', 'realsense'),
                      control_mode=getattr(args, 'control_mode', 'hardware'))
    if args.command == 'deploy':
        with tempfile.TemporaryDirectory(prefix='lite3-selected-') as directory:
            archive = args.payload or Path(directory) / 'service.zip'
            if args.payload:
                build = inspect_payload(archive)
            elif args.source == 'local':
                build = build_payload(BUNDLE_ROOT, archive)
            else:
                branch, _, revision = args.source.partition(':')
                if revision != 'latest':
                    raise ValueError('Use --source local or BRANCH:latest.')
                build = branch_payload(branch, archive)
            current = service.inspect()
            print(current.target, current.output)
            print('Selected Lite3 Server', build.version, build.build_id)
            if current.data.get('missing'):
                raise RuntimeError('Missing host requirements: ' + ', '.join(current.data['missing']))
            operation = service.upgrade if current.data['installed'] else service.install
            if not args.yes and input('Save a backup and activate this build? [y/N] ').strip().lower() != 'y':
                return 1
            result = operation(archive)
    elif args.command == 'doctor':
        result = service.doctor()
    elif args.action == 'rollback':
        result = service.rollback()
    elif args.action == 'logs':
        result = service.logs(args.lines)
    elif args.action == 'restart':
        result = service.restart(args.expect_build)
    elif args.action == 'inspect':
        result = service.inspect()
    else:
        result = service.status()
    if result.output:
        print(result.output)
    if result.build_id:
        print('Service build:', result.build_id)
    return 0

"""Service selection and explicit activation for the command line."""
import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .main import Parser
import asyncio
import sys
import tempfile
from pathlib import Path
from typing import List

from lite3.deployment import branch_payload, build_payload, inspect_payload
from lite3.deployment.remote import BUNDLE_ROOT
from lite3.deployment.service import ServiceResult
from lite3.sdk import Maintenance, Profile


def configure(commands: 'argparse._SubParsersAction[Parser]') -> List[argparse.ArgumentParser]:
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


async def run(profile: Profile, args: argparse.Namespace) -> ServiceResult:
    service = Maintenance(profile, interactive=not args.json, progress=lambda event: print(event.message, file=sys.stderr, flush=True),
                      backend=getattr(args, 'backend', 'realsense'),
                      control_mode=getattr(args, 'control_mode', 'hardware'))
    if args.command == 'deploy':
        with tempfile.TemporaryDirectory(prefix='lite3-selected-') as directory:
            archive = args.payload or Path(directory) / 'service.zip'
            if args.payload:
                build = await asyncio.to_thread(inspect_payload, archive)
            elif args.source == 'local':
                build = await asyncio.to_thread(build_payload, BUNDLE_ROOT, archive)
            else:
                branch, _, revision = args.source.partition(':')
                if revision != 'latest':
                    raise ValueError('Use --source local or BRANCH:latest.')
                build = await asyncio.to_thread(branch_payload, branch, archive)
            current = await service.inspect()
            print(current.target, current.output, file=sys.stderr)
            print('Selected Lite3 Service', build.version, build.build_id, file=sys.stderr)
            if current.data.get('missing'):
                raise RuntimeError('Missing host requirements: ' + ', '.join(current.data['missing']))
            operation = service.upgrade if current.data['installed'] else service.install
            if not args.yes:
                print('Save a backup and activate this build? [y/N] ', file=sys.stderr, flush=True)
                if (await asyncio.to_thread(input)).strip().lower() != 'y':
                    raise RuntimeError('Installation cancelled.')
            result = await operation(archive)
    elif args.command == 'doctor':
        result = await service.doctor()
    elif args.action == 'rollback':
        result = await service.rollback()
    elif args.action == 'logs':
        result = await service.logs(args.lines)
    elif args.action == 'restart':
        result = await service.restart(args.expect_build)
    elif args.action == 'inspect':
        result = await service.inspect()
    else:
        result = await service.status()
    return result

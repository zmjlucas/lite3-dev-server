"""Verify one OpenSSH host key at a time before the first GUI operation."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .askpass import ssh_environment
from .profiles import Profile
from .tunnel import resolve_jump, ssh_options


@dataclass(frozen=True)
class SshSetup:
    """The next host key for the operator to check, or a verified SSH path."""

    verified: bool
    host: str = ''
    fingerprint: str = ''
    missing_tools: tuple[str, ...] = ()


async def ssh_setup(
    profile: Profile,
    *,
    password: str = "'",
    approved: SshSetup | None = None,
    deployment: bool = False,
) -> SshSetup:
    """Check the gateway first. Retry with an approved challenge to trust that exact key.

    OpenSSH checks and updates its own known_hosts file. A changed key is an error.
    A direct HTTP viewer uses no SSH tools. Maintenance always uses SSH.
    """
    if not deployment and (profile.direct or profile.url):
        return SshSetup(True)
    return await asyncio.to_thread(_verify_route, profile, password, approved, deployment)


def _verify_route(profile: Profile, password: str, approved: SshSetup | None, deployment: bool) -> SshSetup:
    tools = ('ssh', 'scp') if deployment else ('ssh',)
    missing = tuple(tool for tool in tools if not shutil.which(tool))
    if missing:
        return SshSetup(False, missing_tools=missing)
    jump = resolve_jump(profile.target, profile.gateway, profile.direct)
    hops = [(profile.target, jump)]
    if jump:
        hops.insert(0, (jump, None))
    for host, via in hops:
        # Ask OpenSSH to negotiate the real key. The helper rejects an unknown
        # fingerprint until the operator accepts it on a separate request.
        with TemporaryDirectory(prefix='lite3-host-') as directory:
            challenge = Path(directory) / 'fingerprint'
            env = ssh_environment(password)
            assert env is not None
            env['LITE3_SSH_CHALLENGE'] = str(challenge)
            if approved and approved.host == host:
                env['LITE3_SSH_APPROVED'] = approved.fingerprint
            command = [
                'ssh',
                *ssh_options(via),
                '-o',
                'StrictHostKeyChecking=ask',
                '-o',
                'FingerprintHash=sha256',
                '-o',
                'UpdateHostKeys=no',
                '-o',
                'NumberOfPasswordPrompts=1',
                '-T',
                host,
                'true',
            ]
            try:
                result = subprocess.run(
                    command,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    errors='replace',
                    timeout=20,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            except subprocess.TimeoutExpired as error:
                raise OSError(f'SSH timed out for {host}. Check the selected route and password.') from error
            if challenge.is_file():
                return SshSetup(False, host, challenge.read_text(encoding='ascii'))
            if result.returncode:
                if 'HOST IDENTIFICATION HAS CHANGED' in result.stderr:
                    raise OSError(
                        f'The saved key for {host} has changed. Ask the operator to verify the host.'
                    )
                if 'Permission denied' in result.stderr:
                    raise OSError(f'SSH sign-in failed for {host}. Check the password in the profile editor.')
                raise OSError(
                    f'Cannot verify SSH for {host}. Check the selected route. {result.stderr.strip()}'
                )
    return SshSetup(True)

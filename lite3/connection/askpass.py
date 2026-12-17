#!/usr/bin/env python3
"""Answer an OpenSSH password request from one Studio operation."""
import os
from pathlib import Path
import sys
from typing import Dict, Optional


def host_key_help(target: str, jump: Optional[str]) -> str:
    commands = 'ssh -J {} {}'.format(jump, target) if jump else 'ssh ' + target
    if jump:
        commands = 'ssh {} first, then {}'.format(jump, commands)
    return ('For a new host, open a terminal and run {}. Verify each host key fingerprint with the '
            'operator before accepting it. Exit each SSH session and retry.').format(commands)


def ssh_environment(password: Optional[str]) -> Optional[Dict[str, str]]:
    if password is None:
        return None
    if not password or any(char in password for char in '\r\n\0'):
        raise ValueError('Enter a password on one line.')
    if getattr(sys, 'frozen', False):
        helper = sys.executable
    else:
        helper = str(Path(__file__).resolve())
    return dict(os.environ, SSH_ASKPASS=helper, SSH_ASKPASS_REQUIRE='force',
                LITE3_ASKPASS_REPLY=password)


def answer() -> int:
    if len(sys.argv) != 2 or 'password' not in sys.argv[1].lower():
        return 1
    print(os.environ.pop('LITE3_ASKPASS_REPLY'))
    return 0


if __name__ == '__main__':
    sys.exit(answer())

#!/usr/bin/env python3
"""Answer an OpenSSH password request from one Studio operation."""

import os
from pathlib import Path
import re
import sys
import sysconfig
from typing import Dict, Optional


def host_key_help(target: str, jump: Optional[str]) -> str:
    commands = 'ssh -J {} {}'.format(jump, target) if jump else 'ssh ' + target
    if jump:
        commands = 'ssh {} first, then {}'.format(jump, commands)
    return (
        'For a new host, retry in Studio and verify each host key fingerprint with the operator. '
        'From a terminal, run {}. Exit each SSH session and retry.'
    ).format(commands)


def ssh_environment(password: Optional[str]) -> Optional[Dict[str, str]]:
    if password is None:
        return None
    if not password or any(char in password for char in '\r\n\0'):
        raise ValueError('Enter a password on one line.')
    if getattr(sys, 'frozen', False):
        helper = sys.executable
    elif os.name != 'nt' and os.access(__file__, os.X_OK):
        helper = str(Path(__file__).resolve())
    else:
        # A wheel installer may strip the executable bit from package files.
        entry = 'lite3.exe' if os.name == 'nt' else 'lite3'
        helper = str(Path(sysconfig.get_path('scripts')) / entry)
    return dict(
        os.environ,
        SSH_ASKPASS=helper,
        SSH_ASKPASS_REQUIRE='force',
        DISPLAY=os.getenv('DISPLAY') or ':0',
        LITE3_ASKPASS_REPLY=password,
    )


def answer() -> int:
    prompt = ' '.join(sys.argv[1:])
    fingerprint = re.search(r'SHA256:[a-zA-Z0-9+/]{43}', prompt)
    if fingerprint and 'LITE3_SSH_CHALLENGE' in os.environ:
        if fingerprint.group() == os.environ.get('LITE3_SSH_APPROVED'):
            print('yes')
            return 0
        Path(os.environ['LITE3_SSH_CHALLENGE']).write_text(fingerprint.group(), encoding='ascii')
        return 1
    if 'password:' in prompt.lower():
        print(os.environ.pop('LITE3_ASKPASS_REPLY'))
        return 0
    return 1


if __name__ == '__main__':
    sys.exit(answer())

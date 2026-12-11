"""Classify HTTP transport failures and report actionable diagnostics."""
import errno
from http.client import IncompleteRead
import logging
import socket
import ssl
from typing import Mapping, Optional
from urllib.error import HTTPError, URLError

from ._logging import safe_log


_LOGGER = logging.getLogger('lite3.sdk.diagnostics')
_NETWORK_ERRNOS = frozenset(
    value for value in (
        getattr(errno, name, None) for name in (
            'ECONNREFUSED', 'ECONNRESET', 'ECONNABORTED', 'ETIMEDOUT',
            'EHOSTUNREACH', 'EHOSTDOWN', 'ENETUNREACH', 'ENETDOWN', 'EPIPE',
        )
    ) if value is not None
)


def report_arm_skip(operation: Mapping[str, object]) -> None:
    """Report an absolute action completed without a target write."""
    if (operation.get('kind') == 'hardware_targets' and operation.get('phase') == 'completed' and
            operation.get('writes') == 0 and operation.get('requested_targets')):
        safe_log(_LOGGER, logging.INFO, 'Arm action skipped: requested targets are within tolerance.')


def _connection_failure(error: BaseException) -> bool:
    """Only diagnose failures that provide evidence of a network problem."""
    if isinstance(error, HTTPError):
        return False
    if isinstance(error, URLError):
        reason = error.reason
        return _connection_failure(reason) if isinstance(reason, BaseException) else False
    if isinstance(error, ssl.SSLError):
        return False
    if isinstance(error, (ConnectionError, TimeoutError, socket.gaierror, IncompleteRead)):
        return True
    return isinstance(error, OSError) and error.errno in _NETWORK_ERRNOS


def diagnose_http_error(origin: Optional[str], error: BaseException) -> None:
    """Log a conditional connection hint while leaving the original error intact."""
    if not _connection_failure(error):
        return
    target = ' to ' + origin if origin else ''
    safe_log(
        _LOGGER, logging.WARNING,
        'HTTP connection%s failed.\n\n'
        'Possible Solution: check the server address, network route, and server availability.\n\n'
        'If you are using a USB connection for Hotspot Wi-fi, use the following command '
        'to open a SSH tunnel:\n\n'
        '  lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
        '--existing-only --url-only --local-port 18080\n\n'
        'Use http://127.0.0.1:18080 as the client URL while the tunnel is running.',
        target,
    )

"""Keep a managed control lease alive between requested actions."""
import threading
import time
from typing import TYPE_CHECKING

from ._managed_lease import _Lease

if TYPE_CHECKING:
    from ._managed import ManagedClient


class _Holding:
    def __init__(self, owner: 'ManagedClient', token: str, sequence: int) -> None:
        self.deadline = float('inf')
        self.monotonic = time.monotonic
        self.cancelled = threading.Event()
        self.lease: _Lease = _Lease(owner._client, token, self, owner._heartbeat_interval, owner._request_timeout)
        self.lease.sequence = sequence
        self.lease.start()

"""Keep a managed control lease alive between requested actions."""
import threading
from typing import TYPE_CHECKING

from ._managed_lease import _Lease

if TYPE_CHECKING:
    from ._managed import ManagedClient


class _Holding:
    def __init__(self, owner: 'ManagedClient', token: str, sequence: int) -> None:
        self.cancelled = threading.Event()
        self.lease: _Lease = _Lease(owner._client, token, self, owner._heartbeat_interval,
                                    min(owner._request_timeout, owner._cleanup_timeout))
        self.lease.sequence = sequence
        self.lease.start()

"""Observe dog stop recovery under the cleanup budget."""
from __future__ import annotations

from typing import Optional, Tuple, TYPE_CHECKING

from lite3.protocol.wire import ControlStatus
from .. import _records
from ._managed_types import _Abort

if TYPE_CHECKING:
    from ._managed_execution import _Execution


def wait_for_stop(status: ControlStatus, execution: _Execution,
                  sequence_id: Optional[str] = None, sequence_ids: Optional[Tuple[str, ...]] = None,
                  zeroed_at: Optional[float] = None, terminal_phase: str = 'completed') -> ControlStatus:
    stop_revision = status['dog'].get('stop_revision')
    while True:
        execution.remaining_time()
        dog = status['dog']
        if dog['error'] or dog['phase'] == 'error' or status['estop']:
            raise _Abort('fault', dog['error'] or 'Dog stop recovery failed or was interrupted')
        sequence = dog.get('sequence')
        if (status['lease_active'] or
                (stop_revision is not None and dog.get('stop_revision') != stop_revision) or
                (sequence_id is not None and
                 (sequence is None or sequence['id'] != sequence_id or sequence['phase'] != terminal_phase or
                  tuple(item['id'] for item in sequence['actions']) != sequence_ids or
                  sequence['zeroed_at'] != zeroed_at))):
            raise _Abort('unknown', 'Dog stop recovery was superseded by another controller')
        if dog['phase'] == 'disarmed':
            return status
        if dog['phase'] != 'stopping':
            raise _Abort('unknown', 'Dog stop recovery was superseded by another controller')
        status = execution.poll_cleanup('status', _records.control_status)

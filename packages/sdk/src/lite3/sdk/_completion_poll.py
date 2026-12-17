"""Schedule completion requests using the start of the previous request."""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .managed._managed_execution import _Execution


class CompletionPoll:
    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.next_at = 0.0

    def wait(self, execution: '_Execution') -> None:
        execution.pause(max(0.0, self.next_at - execution.monotonic()))
        self.next_at = execution.monotonic() + self.interval

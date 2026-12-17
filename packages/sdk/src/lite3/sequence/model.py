"""Portable instructions and results from one execution."""
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional, Tuple

from lite3.sdk._public_types import ActionResult
from lite3.sdk.devices import DIRECTIONS


Params = Dict[str, Any]
MOVES = frozenset('dog.' + name for name in DIRECTIONS)
METHODS = MOVES | {
    'dog.stand_up', 'dog.lie_down', 'dog.stand_still', 'dog.toggle_crawl',
    'dog.set_autonomous', 'arm.move_to', 'arm.jog', 'arm.set_adaptive_elasticity',
}
Phase = Literal['ready', 'running', 'paused', 'checkpoint', 'completed', 'blocked', 'failed', 'cancelled', 'pending']


@dataclass(frozen=True)
class Step:
    method: str
    args: Params
    group: Optional[str] = None
    pose: Optional[str] = None


@dataclass(frozen=True)
class RunResult:
    phase: Phase
    next_index: int
    trace: Tuple[Optional[ActionResult], ...]
    reason: Optional[str] = None


def label(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Enter a nonempty label')
    return value

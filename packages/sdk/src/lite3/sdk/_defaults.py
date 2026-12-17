"""Private context-local inputs for SDK completion checks and arm requests."""
import math
from contextvars import ContextVar

from .angles import Angle, Deg, _degrees


_default_tolerance: ContextVar[Angle] = ContextVar("tolerance", default=Deg(5))
_default_completion_frequency = ContextVar("completion_frequency", default=20.0)
_default_strict = ContextVar("strict", default=True)


def get_default_strict() -> bool:
    """Return the context-local verification mode for new executions."""
    return _default_strict.get()


def set_default_strict(strict: bool) -> None:
    """Set verification for subsequent managed executions and direct requests.

    The default is True. In strict mode a managed client raises VerificationError
    for a failed required check after delivery. It raises ExecutionError if it
    cannot complete the command. Both exceptions carry the result.

    With False the client logs a failed check and can continue after delivery.
    Missing inputs, loss of control, and confirmed loss of balance during dog
    movement still stop the execution. A cleanup failure raises CleanupError
    in either mode. A change applies to this context.
    """
    if type(strict) is not bool:
        raise TypeError('strict must be a boolean')
    _default_strict.set(strict)


def get_default_completion_frequency() -> float:
    """Return the default completion-check frequency in hertz."""
    return _default_completion_frequency.get()


def set_default_completion_frequency(hz: float) -> None:
    """Set the frequency for subsequent SDK executions and direct requests."""
    valid = isinstance(hz, (int, float)) and not isinstance(hz, bool)
    try:
        valid = valid and math.isfinite(hz)
    except OverflowError:
        valid = False
    if not valid or hz <= 0:
        raise ValueError('completion frequency must be a finite positive number')
    _default_completion_frequency.set(float(hz))


def get_default_tolerance() -> Angle:
    """Return the current SDK arm tolerance, initially ``Deg(5)``."""
    return _default_tolerance.get()


def set_default_tolerance(tolerance: Angle) -> None:
    """Set the arm tolerance for subsequent SDK calls and new action objects.

    Use a finite, nonnegative ``Deg`` or ``Rad`` value. This setting applies
    to the current Python process, including sync and async clients.
    Existing action objects retain their tolerance. An explicit
    ``tolerance=`` argument takes precedence over this default.
    """
    degrees = _degrees([tolerance])[0]
    if degrees < 0:
        raise ValueError('tolerance must be nonnegative')
    _default_tolerance.set(tolerance)

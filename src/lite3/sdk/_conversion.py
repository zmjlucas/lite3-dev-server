"""Convert wire results and errors into public SDK values."""
from typing import Any, Awaitable, Callable, Type, TypeVar, cast

from . import api, _camera, _client
from .managed import _managed
from .managed._policy import SequenceStatus
from ._records import from_wire
from ._public_types import (ActionResult, SequenceResult, DevClientError, CameraClientError,
                            PreflightError, DevClientTimeout, CameraFrameUnavailable)


def _arm_operation_record(value: Any) -> api.ArmOperation:
    return cast(api.ArmOperation, from_wire(cast(Type[Any], api.ArmOperation), value))


def _arm_state_record(value: Any) -> api.ArmState:
    return cast(api.ArmState, from_wire(cast(Type[Any], api.ArmState), value))


def _arm_reconnect_record(value: Any) -> api.ArmReconnectResponse:
    return cast(api.ArmReconnectResponse, from_wire(cast(Type[Any], api.ArmReconnectResponse), value))


def _action_result(value: _managed.ActionResult) -> ActionResult:
    return ActionResult(value.phase, value.action_id, value.reason,
                        from_wire(api.ControlStatus, value.status) if value.status is not None else None,
                        _arm_operation_record(value.operation) if value.operation is not None else None,
                        value.cleanup_error)


def _sequence_result(value: _managed.SequenceResult, action_count: int) -> SequenceResult:
    if value._stopped_by_policy:
        status = SequenceStatus.STOPPED_BY_POLICY
    else:
        status = {'completed': SequenceStatus.FINISHED, 'cancelled': SequenceStatus.INTERRUPTED,
                  'timed_out': SequenceStatus.TIMED_OUT, 'fault': SequenceStatus.FAILED}.get(
                      value.phase, SequenceStatus.INDETERMINATE)
    results = tuple(_action_result(item) for item in value.results)
    trace = results + (None,) * (action_count - len(results))
    return SequenceResult(status, trace, value.reason, value.cleanup_error)


def _convert_error(error: Exception) -> Exception:
    if isinstance(error, _client.PreflightError):
        return PreflightError(from_wire(api.PreflightResult, error.result))
    if isinstance(error, _client.DevClientTimeout):
        return DevClientTimeout(error.operation_id,
                                _arm_operation_record(error.operation) if error.operation is not None else None)
    if isinstance(error, _camera.CameraFrameUnavailable):
        return CameraFrameUnavailable(from_wire(api.CameraHealth, error.health))
    return error


_T = TypeVar('_T')


def _call(operation: Callable[[], _T]) -> _T:
    try:
        return operation()
    except (DevClientError, CameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise


async def _await(operation: Awaitable[_T]) -> _T:
    try:
        return await operation
    except (DevClientError, CameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise

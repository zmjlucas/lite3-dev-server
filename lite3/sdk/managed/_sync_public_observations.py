"""Blocking typed observations for the synchronous managed client."""
from functools import partial
from typing import Any

from .. import api
from .._conversion import _arm_operation_record, _arm_state_record, _call
from .._records import from_wire


class _SyncObservations:
    _observer: Any

    def _read_status(self) -> Any:
        return _call(lambda: self._observer._observe_sync(self._observer._observer.status))

    def status(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, self._read_status())

    def _get_dog_status(self) -> api.DogStatus:
        return from_wire(api.DogStatus, self._read_status()['dog'])

    def _get_arm_status(self) -> api.ArmStatus:
        return from_wire(api.ArmStatus, self._read_status()['arm'])

    def _get_arm_state(self) -> api.ArmState:
        value = _call(lambda: self._observer._observe_sync(self._observer._observer.arm_state))
        return _arm_state_record(value)

    def _get_dog_action_status(self, action_id: str) -> api.DogActionStatus:
        operation = partial(self._observer._observer.dog_action_status, action_id)
        return from_wire(api.DogActionStatus, _call(lambda: self._observer._observe_sync(operation)))

    def _get_arm_operation(self, operation_id: str) -> api.ArmOperation:
        operation = partial(self._observer._observer.arm_operation, operation_id)
        return _arm_operation_record(_call(lambda: self._observer._observe_sync(operation)))

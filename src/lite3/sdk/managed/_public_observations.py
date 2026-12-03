"""Typed observation methods shared by managed SDK clients."""
from typing import Any, cast

from .. import api
from .._conversion import _arm_operation_record, _arm_state_record, _await
from .._records import from_wire


class _Observations:
    _observer: Any

    async def get_status(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, await _await(self._observer.get_status()))

    async def get_dog_status(self) -> api.DogStatus:
        return from_wire(api.DogStatus, await _await(self._observer.get_dog_status()))

    async def get_speed(self) -> api.SpeedLevel:
        return cast(api.SpeedLevel, await _await(self._observer.get_speed()))

    async def get_arm_status(self) -> api.ArmStatus:
        return from_wire(api.ArmStatus, await _await(self._observer.get_arm_status()))

    async def get_arm_state(self) -> api.ArmState:
        return _arm_state_record(await _await(self._observer.get_arm_state()))

    async def get_dog_action_status(self, action_id: str) -> api.DogActionStatus:
        return from_wire(api.DogActionStatus, await _await(self._observer.get_dog_action_status(action_id)))

    async def get_arm_operation(self, operation_id: str) -> api.ArmOperation:
        return _arm_operation_record(await _await(self._observer.get_arm_operation(operation_id)))

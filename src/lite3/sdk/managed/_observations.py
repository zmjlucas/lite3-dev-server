"""Typed observation methods shared by the managed clients."""
from typing import Callable, TypeVar

from lite3.protocol.wire import ArmOperation, ArmState, ArmStatus, ControlStatus, DogActionStatus, DogStatus, SpeedLevel
from .._client import DevClient


_Response = TypeVar('_Response')


class ManagedObservations:
    """Awaitable observer calls over the SDK's validated read endpoints."""

    _observer: DevClient

    async def _observe(self, operation: Callable[[], _Response]) -> _Response:
        raise NotImplementedError

    async def get_status(self) -> ControlStatus:
        """Read the current service status without acquiring control."""
        return await self._observe(self._observer.status)

    async def get_dog_status(self) -> DogStatus:
        """Read the dog status and its feedback from a service snapshot."""
        return (await self.get_status())['dog']

    async def get_speed(self) -> SpeedLevel:
        """Return the selected dog speed level."""
        return (await self.get_dog_status())['speed_level']

    async def get_arm_status(self) -> ArmStatus:
        """Read arm metadata, targets and cached feedback from a service snapshot."""
        return (await self.get_status())['arm']

    async def get_arm_state(self) -> ArmState:
        """Request an arm state sample; inspect observed to identify feedback."""
        return await self._observe(self._observer.arm_state)

    async def get_dog_action_status(self, action_id: str) -> DogActionStatus:
        """Read a retained dog action by ID without changing ownership."""
        return await self._observe(lambda: self._observer.dog_action_status(action_id))

    async def get_arm_operation(self, operation_id: str) -> ArmOperation:
        """Read the active or retained arm operation by ID."""
        return await self._observe(lambda: self._observer.arm_operation(operation_id))

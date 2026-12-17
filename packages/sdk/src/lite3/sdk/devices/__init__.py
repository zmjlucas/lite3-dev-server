"""Device calls shared by the async client and sequence builder."""
from __future__ import annotations
from typing import TYPE_CHECKING, cast, Any, Callable, Dict, Generic, Literal, Optional, TypeVar

from .. import api, _public_types as private
from ..angles import Angle

if TYPE_CHECKING:
    from ..managed.robot import Robot

T = TypeVar('T')
S = TypeVar('S')
A = TypeVar('A')
C = TypeVar('C')
R = TypeVar('R')
Params = Dict[str, Any]
JOINTS = ('base', 'shoulder', 'elbow', 'wrist', 'hand')
POSTURES = {'stand_up': 'standUpIfNot', 'lie_down': 'lieDownIfNot'}
DIRECTIONS = ('move_forward', 'move_backward', 'move_left', 'move_right', 'turn_left', 'turn_right')


def action(name: str, params: Params) -> private.SequenceAction:
    """Translate a validated public instruction to a private engine record."""
    device, method = name.split('.')
    values = dict(params)
    if device == 'dog':
        if method in POSTURES:
            return private.DogPosture(cast(api.DogPostureName, POSTURES[method]), **values)
        if method in DIRECTIONS:
            return private.DogAction(cast(api.DogActionName, method), **values)
        if method == 'stand_still':
            return private.StandStill(**values)
        if method == 'toggle_crawl':
            return private.ToggleCrawl(**values)
        if method == 'set_autonomous':
            return private.SetAutonomous(**values)
    if device == 'arm':
        if method == 'set_adaptive_elasticity':
            return private.SetAdaptiveElasticity(**values)
        joints = {k: values.pop(k) for k in JOINTS if k in values}
        if not joints or (method == 'jog' and len(joints) != 1):
            raise ValueError('Specify one joint for jog and at least one joint for move_to')
        if method == 'move_to':
            return private.ArmAction(api.ArmTargets(**joints), **values)
        if method == 'jog':
            joint, delta = next(iter(joints.items()))
            return private.ArmJog(cast(api.ArmJoint, joint), delta, **values)
    if name == 'sequence.wait':
        return private.Stall(**values)
    raise ValueError('Unknown instruction: ' + name)


class Commands(Generic[T]):
    def __init__(self, submit: Callable[[str, Params], T]) -> None:
        self._submit = submit

    def _send(self, name: str, arguments: Params) -> T:
        values = {k: v for k, v in arguments.items() if k != 'self' and v is not None}
        action(name, values)
        return self._submit(name, values)


class DogCommands(Commands[T]):
    def stand_up(self, *, timeout: float = 30.) -> T:
        return self._send('dog.stand_up', locals())

    def lie_down(self, *, timeout: float = 30.) -> T:
        return self._send('dog.lie_down', locals())

    def stand_still(self, duration: float, *, timeout: float = 30.) -> T:
        return self._send('dog.stand_still', locals())

    def set_autonomous(self, enabled: bool, *, timeout: float = 30.) -> T:
        return self._send('dog.set_autonomous', locals())

    def toggle_crawl(self, *, timeout: float = 30.) -> T:
        return self._send('dog.toggle_crawl', locals())

    def move_forward(self, *, speed: float = .1, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.move_forward', locals())

    def move_backward(self, *, speed: float = .1, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.move_backward', locals())

    def move_left(self, *, speed: float = .1, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.move_left', locals())

    def move_right(self, *, speed: float = .1, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.move_right', locals())

    def turn_left(self, *, speed: float = .2, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.turn_left', locals())

    def turn_right(self, *, speed: float = .2, duration: float = 1., timeout: float = 30.) -> T:
        return self._send('dog.turn_right', locals())


class ArmCommands(Commands[T]):
    def move_to(self, *, base: Optional[Angle] = None, shoulder: Optional[Angle] = None,
                elbow: Optional[Angle] = None, wrist: Optional[Angle] = None, hand: Optional[Angle] = None,
                speed: Optional[Angle] = None, acceleration: Optional[Angle] = None,
                interpolation: Optional[Literal['quintic']] = None, tolerance: Optional[Angle] = None,
                timeout: float = 30.) -> T:
        return self._send('arm.move_to', locals())

    def jog(self, *, base: Optional[Angle] = None, shoulder: Optional[Angle] = None,
            elbow: Optional[Angle] = None, wrist: Optional[Angle] = None, hand: Optional[Angle] = None,
            speed: Optional[Angle] = None, acceleration: Optional[Angle] = None,
            tolerance: Optional[Angle] = None, timeout: float = 30.) -> T:
        return self._send('arm.jog', locals())

    def set_adaptive_elasticity(self, enabled: bool, *, timeout: float = 30.) -> T:
        return self._send('arm.set_adaptive_elasticity', locals())


class DogReader:
    """Read dog state independently of the control lease."""

    def __init__(self, robot: Robot) -> None:
        self._robot = robot

    async def status(self) -> api.DogStatus:
        return await self._robot._get_dog_status()

    async def operation(self, action_id: str) -> api.DogActionStatus:
        return await self._robot._get_dog_action_status(action_id)


class ArmReader:
    """Read cached state or explicitly request a fresh serial sample."""

    def __init__(self, robot: Robot) -> None:
        self._robot = robot

    async def status(self) -> api.ArmStatus:
        return await self._robot._get_arm_status()

    async def sample(self) -> api.ArmState:
        return await self._robot._get_arm_state()

    async def operation(self, operation_id: str) -> api.ArmOperation:
        return await self._robot._get_arm_operation(operation_id)

    async def reconnect(self) -> api.ArmReconnectResponse:
        return cast(api.ArmReconnectResponse, await self._robot._observe('arm_reconnect'))


class Dog(DogCommands[T], Generic[T, C]):
    def __init__(self, host: Any) -> None:
        super().__init__(host._submit)
        self._host = host

    def velocity(self, *, vx: float = 0., vy: float = 0., yaw: float = 0., ttl: float = .3) -> C:
        """Refresh only while the input is held. Requires a control session."""
        return cast(C, self._host._drive('dog/velocity', dict(vx=vx, vy=vy, yaw=yaw, ttl=ttl)))

    def end_drive(self) -> C:
        return cast(C, self._host._drive('dog/end-drive', {}))


class Speaker(Generic[S, T]):
    def __init__(self, host: Any) -> None:
        self._host = host

    def status(self) -> S:
        return cast(S, self._host._observe('speaker_status'))

    def query(self) -> T:
        return cast(T, self._host._observe('query_speaker'))

    def set_enabled(self, enabled: bool) -> T:
        return cast(T, self._host._observe('set_speaker', enabled))

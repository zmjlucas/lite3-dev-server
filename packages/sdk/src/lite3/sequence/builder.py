"""Build a sequence without a connection or control lease."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import math
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

from lite3.sdk.angles import Angle, Deg, Rad
from lite3.sdk.devices import ArmCommands, DogCommands, JOINTS, action
from lite3.sdk.settings import requirements
from lite3.sdk.managed.session import Control
from lite3.sdk.managed._async_utils import run_blocking
from . import codec
from .executor import Runner
from .model import MOVES, Params, RunResult, Step, label as check_label


class Sequence:
    def __init__(self, *, constraints: Optional[Params] = None) -> None:
        self.dog: DogCommands[None] = DogCommands(self._append)
        self.arm: ArmCommands[None] = ArmCommands(self._append)
        if constraints is not None and not isinstance(constraints, dict):
            raise ValueError('Constraints must be an object')
        self._constraints = requirements(constraints or {})
        self._steps: List[Step] = []
        self._poses: Dict[str, Params] = {}
        self._group: Optional[str] = None

    @property
    def steps(self) -> Tuple[Step, ...]:
        return tuple(deepcopy(self._steps))

    @property
    def poses(self) -> Dict[str, Params]:
        return deepcopy(self._poses)

    @property
    def constraints(self) -> Params:
        return deepcopy(self._constraints)

    def with_constraints(self, constraints: Params) -> 'Sequence':
        """Apply additional limits to a separate copy of this sequence."""
        data = self.to_dict()
        data['constraints'] = requirements(self._constraints, constraints)
        return Sequence.from_dict(data)

    def _append(self, method: str, args: Params) -> None:
        if self._group and method not in MOVES:
            raise ValueError('A continuous group permits only timed dog translations and turns')
        if 'enabled' in args and type(args['enabled']) is not bool:
            raise ValueError('enabled must be a boolean')
        if method in ('arm.move_to', 'arm.jog'):
            angular = next(value for key, value in args.items() if key in JOINTS)
            for key, default in (('speed', 1. if method == 'arm.jog' else 10.), ('acceleration', 10.)):
                if key not in args:
                    args[key] = Rad(math.radians(default)) if isinstance(angular, Rad) else Deg(default)
        self._steps.append(Step(method, args, group=self._group))

    def wait(self, seconds: float) -> None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError('Wait duration must be positive and finite')
        self._append('wait', {'seconds': seconds})

    def checkpoint(self, label: str) -> None:
        self._append('checkpoint', {'label': check_label(label)})

    def save_pose(self, name: str, **joints: Angle) -> None:
        if check_label(name) in self._poses or not joints or set(joints) - set(JOINTS):
            raise ValueError('Use a unique pose name and full joint names')
        action('arm.move_to', dict(joints))
        self._poses[name] = dict(joints)

    def move_to_pose(self, name: str, **options: Any) -> None:
        if check_label(name) not in self._poses or set(options).intersection(JOINTS):
            raise ValueError('Select an embedded pose without overriding its joint targets')
        self.arm.move_to(**self._poses[name], **options)
        step = self._steps[-1]
        self._steps[-1] = replace(step, pose=name)

    @contextmanager
    def continuous(self, name: Optional[str] = None) -> Iterator[None]:
        """Only this block can combine consecutive translations and turns."""
        start = len(self._steps)
        group = check_label(name) if name is not None else 'group-{}'.format(start + 1)
        if self._group is not None or any(step.group == group for step in self._steps):
            raise ValueError('Use a distinct name for each continuous group')
        self._group = group
        try:
            yield
            if len(self._steps) == start:
                raise ValueError('Add movements to the continuous group')
        except BaseException:
            del self._steps[start:]
            raise
        finally:
            self._group = None

    def runner(self, control: Control) -> Runner:
        return Runner(control, self.steps, self.constraints)

    async def execute(self, control: Control) -> RunResult:
        """Run to a checkpoint or terminal outcome. Use runner() to continue in steps."""
        return await self.runner(control).run()

    def to_dict(self) -> Params:
        return codec.encode(self)

    @classmethod
    def from_dict(cls, data: Params) -> 'Sequence':
        return codec.decode(data)

    def dumps(self) -> str:
        return codec.dumps(self)

    @classmethod
    def loads(cls, text: str) -> 'Sequence':
        return codec.loads(text)

    async def save(self, path: Union[str, Path]) -> None:
        await run_blocking(Path(path).write_text, self.dumps(), encoding='utf-8')

    @classmethod
    async def load(cls, path: Union[str, Path]) -> 'Sequence':
        return cls.loads(await run_blocking(Path(path).read_text, encoding='utf-8'))

"""Generate standalone Python or a loader for a reviewed sequence."""
from itertools import groupby
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Literal, Optional

from lite3.connection.profiles import Profile
from lite3.sdk.angles import Deg, Rad
from lite3.sdk.devices import JOINTS
from lite3.sdk.settings import ExecutionSettings, requirements
from .builder import Sequence


def _value(value: Any) -> str:
    if isinstance(value, (Deg, Rad)):
        return '{}({!r})'.format(type(value).__name__, value.value)
    return repr(value)


def _call(method: str, **values: Any) -> str:
    return 'sequence.{}({})'.format(method, ', '.join(
        '{}={}'.format(key, _value(value)) for key, value in values.items()))


def export_python(sequence: Sequence, *, target: str,
                  mode: Literal['readable', 'loader'] = 'readable',
                  companion: str = 'sequence.json',
                  settings: Optional[ExecutionSettings] = None) -> str:
    """Generate an async program. Only its main entry point opens a connection."""
    if not isinstance(target, str) or not target:
        raise ValueError('Specify the HTTP target without credentials')
    Profile(url=target)
    settings = settings or ExecutionSettings()
    limits = requirements(sequence.constraints, settings.constraints)
    control_options = 'strict={!r}, tolerance={}, completion_frequency={!r}'.format(
        settings.strict, _value(settings.tolerance), settings.completion_frequency)
    lines = ['import asyncio', 'import sys']
    if mode == 'loader':
        if (not companion or companion != PurePosixPath(companion).name
                or companion != PureWindowsPath(companion).name or companion == '..'):
            raise ValueError('Use a companion filename in the same directory as the script')
        lines.append('from pathlib import Path')
    elif mode != 'readable':
        raise ValueError('Select readable or loader mode')
    lines.extend(['', 'from lite3.sdk import Deg, Rad, Robot, RunResult, Sequence', '',
                  'TARGET = {!r}'.format(target), '', '',
                  'def build() -> Sequence:'])
    if mode == 'loader':
        lines.append('    sequence = Sequence.loads(Path(__file__).with_name({!r}).read_text(encoding="utf-8"))'.format(companion))
        lines.append('    return sequence.with_constraints({!r})'.format(limits))
    else:
        lines.append('    sequence = Sequence(constraints={!r})'.format(limits))
        for name, joints in sequence.poses.items():
            lines.append('    ' + _call('save_pose', name=name, **joints))
        for group, steps in groupby(sequence.steps, lambda entry: entry.group):
            indent = '    '
            if group:
                lines.append('    with sequence.continuous({!r}):'.format(group))
                indent += '    '
            for step in steps:
                if step.pose is not None:
                    options = {key: value for key, value in step.args.items() if key not in JOINTS}
                    lines.append(indent + _call('move_to_pose', name=step.pose, **options))
                else:
                    lines.append(indent + _call(step.method, **step.args))
        lines.append('    return sequence')
    lines.append('''

async def run(robot: Robot) -> RunResult:
    sequence = await asyncio.to_thread(build)
    async with robot.control(''' + control_options + ''') as control:
        runner = sequence.runner(control)
        while True:
            result = await runner.run()
            if result.phase != 'checkpoint' or sys.stdin is None or not sys.stdin.isatty():
                return result
            try:
                answer = await asyncio.to_thread(input, f"{result.reason}  Continue? [yes/no] ")
            except EOFError:
                return result
            if answer.strip().lower() != 'yes':
                return result
            runner.confirm()


async def main() -> None:
    async with Robot(TARGET) as robot:
        result = await run(robot)
        print(result.phase, result.reason or '')
        if result.phase != 'completed':
            raise SystemExit(1)


if __name__ == '__main__':
    asyncio.run(main())
''')
    return '\n'.join(lines)

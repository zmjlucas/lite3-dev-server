"""Default startup checks for the public managed clients."""
from typing import TYPE_CHECKING

from .._public_types import ActionResult, SetAdaptiveElasticity, SetAutonomous

if TYPE_CHECKING:
    from .async_client import AsyncManagedClient
    from .client import ManagedClient


def _report_startup_result(label: str, result: ActionResult) -> None:
    if result.phase not in ('completed', 'commanded_unverified') or result.cleanup_error:
        raise RuntimeError('{} startup command failed: phase={}, reason={}, cleanup_error={}'.format(
            label, result.phase, result.reason, result.cleanup_error))
    if result.phase == 'commanded_unverified':
        print('{} enable command sent; actual mode unverified.'.format(label))
    else:
        print('{} enable command completed.'.format(label))


def _print_default_notice(client_name: str) -> None:
    print('[notice] You are seeing this message because you are using the default startup hook for '
          '`{}`. To customize the startup hook, see '
          'https://zmjlucas.github.io/lite3-dev-server/startup-hook/.'.format(client_name))


def default_sync_startup_hook(robot: 'ManagedClient') -> None:
    """Read status and send the default mode commands during synchronous startup."""
    print('Dog status:', robot.get_dog_status())
    print('Arm status:', robot.get_arm_status())
    print('Camera sources:', robot.camera_sources())
    _report_startup_result('Adaptive elasticity', robot.run(SetAdaptiveElasticity(True)))
    _report_startup_result('Autonomous mode', robot.run(SetAutonomous(True)))


async def default_async_startup_hook(robot: 'AsyncManagedClient') -> None:
    """Read status and send the default mode commands during asynchronous startup."""
    print('Dog status:', await robot.get_dog_status())
    print('Arm status:', await robot.get_arm_status())
    print('Camera sources:', await robot.camera_sources())
    _report_startup_result('Adaptive elasticity', await robot.run(SetAdaptiveElasticity(True)))
    _report_startup_result('Autonomous mode', await robot.run(SetAutonomous(True)))

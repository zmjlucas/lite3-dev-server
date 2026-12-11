"""Default startup checks for the public managed clients."""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .async_client import AsyncManagedClient
    from .client import ManagedClient


def _print_default_notice(client_name: str) -> None:
    print('[notice] You are seeing this message because you are using the default startup hook for '
          '`{}`. To customize the startup hook, see '
          'https://zmjlucas.github.io/lite3-dev-server/startup-hook/.'.format(client_name))


def default_sync_startup_hook(robot: 'ManagedClient') -> None:
    """Print dog, arm, and camera status during synchronous startup."""
    print('Dog status:', robot.get_dog_status())
    print('Arm status:', robot.get_arm_status())
    print('Camera sources:', robot.camera_sources())


async def default_async_startup_hook(robot: 'AsyncManagedClient') -> None:
    """Print dog, arm, and camera status during asynchronous startup."""
    print('Dog status:', await robot.get_dog_status())
    print('Arm status:', await robot.get_arm_status())
    print('Camera sources:', await robot.camera_sources())

"""Default startup checks for the public managed clients."""
import logging
from typing import TYPE_CHECKING

from .._logging import safe_log
from .._public_types import CameraClientError

if TYPE_CHECKING:
    from .async_client import AsyncManagedClient
    from .client import ManagedClient

_LOGGER = logging.getLogger('lite3.sdk.startup')


def _print_default_notice(client_name: str) -> None:
    safe_log(_LOGGER, logging.INFO, 'You are seeing this message because you are using the default startup hook for '
             '`%s`. To customize the startup hook, see '
             'https://zmjlucas.github.io/lite3-dev-server/startup-hook/.', client_name)



def default_sync_startup_hook(robot: 'ManagedClient') -> None:
    if robot.compatibility and robot.compatibility.control:
        print('Dog status:', robot.dog.status())
        print('Arm status:', robot.arm.status())
    try:
        print('Camera sources:', robot.camera.sources())
    except CameraClientError as error:
        safe_log(_LOGGER, logging.WARNING, 'Camera unavailable: %s', error)


async def default_async_startup_hook(robot: 'AsyncManagedClient') -> None:
    if robot.compatibility and robot.compatibility.control:
        print('Dog status:', await robot.dog.status())
        print('Arm status:', await robot.arm.status())
    try:
        print('Camera sources:', await robot.camera.sources())
    except CameraClientError as error:
        safe_log(_LOGGER, logging.WARNING, 'Camera unavailable: %s', error)

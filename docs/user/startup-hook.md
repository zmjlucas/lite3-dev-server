# Managed client startup hooks

`AsyncManagedClient` and `ManagedClient` run a startup hook when you enter their context. The hook finishes before the context body starts. It checks the service and sends the default mode commands.

!!! warning "Prepare the arm"
    The default hook sends the adaptive elasticity command. This command can change holding torque and cause the arm to move or drop. Clear the work area and prepare an independent physical stop before you enter the context. The command also clears the saved arm targets. Send all five targets again before a jog or a partial target action.

## Default startup

The default hook performs these steps in order:

1. Read and print the dog status.
2. Read and print the arm status.
3. Read and print the camera source catalog.
4. Send `SetAdaptiveElasticity(True)` and report the result.
5. Send `SetAutonomous(True)` and report the result.

The client then prints a notice with a link to this page. The notice names the client in use. An empty camera catalog passes the startup check.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        print("Startup finished")

asyncio.run(main())
```

Use `with ManagedClient(...)` for a synchronous program. It runs the same checks before the body starts. Creating a client without entering its context does not run the hook.

!!! note "Check the mode"
    A successful mode command usually returns `commanded_unverified`. This confirms that the service sent the command. The available feedback cannot confirm the selected physical mode. The hook prints this result and continues. Each later action still has its own preflight checks.

## Replace the hook

Pass a callable as `startup_hook`. It receives the client. An asynchronous client requires an `async def` hook. This example runs the default steps, then checks that dog output is available:

```python
import asyncio
from lite3.sdk import AsyncManagedClient, default_async_startup_hook

async def startup(robot):
    await default_async_startup_hook(robot)
    dog = await robot.get_dog_status()
    if not dog.motion_enabled:
        raise RuntimeError("Dog output is unavailable")

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=startup) as robot:
        print("Custom startup finished")

asyncio.run(main())
```

The custom hook replaces the default selection. Call `default_async_startup_hook(robot)` inside it when you want the default steps. The default notice appears only when the client selects the built-in hook directly.

For a synchronous client, use a regular function and call the synchronous default hook:

```python
from lite3.sdk import ManagedClient, default_sync_startup_hook

def startup(robot):
    default_sync_startup_hook(robot)
    dog = robot.get_dog_status()
    if not dog.motion_enabled:
        raise RuntimeError("Dog output is unavailable")

with ManagedClient("http://192.168.1.103:8080", startup_hook=startup) as robot:
    print("Custom startup finished")
```

A synchronous client rejects a hook that returns an awaitable. Use a regular function for `ManagedClient`.

A hook passes when it returns. Raise an exception to stop startup. The client closes and passes the exception to the caller. The default hook also stops on a failed query, a failed command result, or a cleanup error. Commands already sent to the robot remain in effect.

## Skip startup

Pass `startup_hook=None` when your program must enter the context without the default commands. For example, this reads dog state without taking control:

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        print(await robot.get_dog_status())

asyncio.run(main())
```

The same argument works with `ManagedClient`. If you skip startup, prepare the robot and check the conditions for each action in your program.

## Synchronous observation changes

`ManagedClient` now returns observations directly. Remove `await` from calls to `get_status()`, `get_dog_status()`, `get_arm_status()`, `get_arm_state()`, `get_dog_action_status()`, and `get_arm_operation()` on this client. These calls block the calling thread. The observation methods of `AsyncManagedClient` continue to use `await`.

## Default hook source

The SDK module below contains the two default hooks and their shared reporting code. The context manager calls the notice function when it selects a default hook directly. Use the examples above to customize startup in your program.

```python
--8<-- "src/lite3/sdk/managed/_startup.py"
```

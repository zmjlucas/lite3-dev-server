# Managed client startup hooks

`AsyncManagedClient` and `ManagedClient` check the control protocol when you enter their context. The default startup hook then reads and prints status before the context body starts. The camera catalog read also checks the camera protocol. See [Release and protocol headers](maintenance.md#build-identification).

## Default startup

The default hook performs these steps in order:

1. Read and print the dog status.
2. Read and print the arm status.
3. Read and print the camera source catalog.

The status lines go to standard output.

After these checks, the client queues an INFO notice with the client name and a link to this page. The SDK writes the notice to standard error by default. The notice can appear after the context body starts. A logging level of WARNING or higher filters the notice. See [Errors and logs](sdk-cli.md#errors-and-logs) for logging options.

An empty camera catalog passes the startup check.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        print("Startup finished")

asyncio.run(main())
```

Use `with ManagedClient(...)` for a synchronous program. It runs the same checks before the body starts. Creating a client without entering its context does not run the hook.

Each later action still has its own preflight checks.

## Customize the hook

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

The custom hook replaces the default selection. Call `default_async_startup_hook(robot)` inside it when you want the default steps. The client queues the default notice only when it selects the built-in hook directly.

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

A hook passes when it returns. Raise an exception to stop startup. The client closes and passes the exception to the caller. The default hook stops if a status or camera query fails. Commands sent by a custom hook remain in effect.

## Skip startup

Pass `startup_hook=None` when your program must enter the context without the default status output. For example, this reads dog state without taking control:

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        print(await robot.get_dog_status())

asyncio.run(main())
```

The same argument works with `ManagedClient`. Setting `startup_hook=None` skips the hook. The control compatibility check and the checks for each action still run. Camera requests check the camera protocol when you use them.

## Synchronous observation changes

`ManagedClient` now returns observations directly. Remove `await` from calls to `get_status()`, `get_dog_status()`, `get_arm_status()`, `get_arm_state()`, `get_dog_action_status()`, and `get_arm_operation()` on this client. These calls block the calling thread. The observation methods of `AsyncManagedClient` continue to use `await`.

## Default hook source

The SDK module below contains the two default hooks and the startup notice. The context manager calls the notice function when it selects a default hook directly. Use the examples above to customize startup in your program.

```python
--8<-- "src/lite3/sdk/managed/_startup.py"
```

# Managed client startup hooks

When you enter `async with AsyncManagedClient(...)` or `with ManagedClient(...)`, the SDK checks the connection and then runs a startup hook. The hook is a function that runs before the first line inside the block.

Keep the default hook to [see the startup report](#default-startup). To print only your program's output, [skip the hook](#skip-the-startup-report). If your program needs a particular device, [add a check](#customize-the-hook) that stops startup when the device is unavailable.

## Default startup

Run this example to see which requests finish before your program starts.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080"):
        print("Startup finished")

asyncio.run(main())
```

The SDK prints three records to standard output in this order.

| Output label | What to look for |
| --- | --- |
| `Dog status` | `feedback.fresh` and `feedback.reason` show whether you have current dog feedback. |
| `Arm status` | `cached_feedback` holds the last available sample. The hook leaves the arm's serial connection alone. |
| `Camera sources` | `sources` lists the detected cameras. An empty list is a valid reply. |

If you see `Startup finished`, the service answered all three requests. A device can still be unavailable. For example, a disconnected camera can leave the list empty. Each action has its own checks.

!!! note "Why the SDK prints a link to this page"
    The default hook also produces an `INFO` message on standard error. It can appear after `Startup finished`. To keep the three status records and hide informational messages, [set the log level to `WARNING`](sdk-cli.md#errors-and-logs).

<a id="skip-startup"></a>

## Skip the startup report

Pass `startup_hook=None` to skip the three status requests and the notice. The initial control compatibility check still runs. The SDK checks camera compatibility when you request a camera.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        dog = await robot.get_dog_status()
        print("Posture:", dog.feedback.posture)

asyncio.run(main())
```

This program requests only the dog status after the connection check. The same argument works with `ManagedClient`.

## Customize the hook

A custom hook replaces the default hook. It receives the client. Return from the function to start the program, or raise an exception to stop startup. In this example, the program requires an available arm camera.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def require_arm_camera(robot):
    catalog = await robot.camera_sources()
    if not any(source.kind == "arm" and source.available for source in catalog.sources):
        raise RuntimeError("Connect the arm camera and check the source list.")

async def main():
    async with AsyncManagedClient(
        "http://192.168.1.103:8080", startup_hook=require_arm_camera
    ) as robot:
        frame = await robot.get_camera_frame("arm")
        print("Received an image from", frame.source_id)

asyncio.run(main())
```

The final line shows which camera supplied an image. If several arm cameras appear in the list, [choose a source ID](cameras.md#choose-a-camera).

To keep the default report too, import `default_async_startup_hook` from `lite3.sdk` and put `await default_async_startup_hook(robot)` at the start of your hook. The SDK prints the link to this page only when it selects the built-in hook directly.

<a id="synchronous-observation-changes"></a>

### Synchronous programs

Use a regular function with `ManagedClient`. The following hook prints the default report and checks that the service allows dog commands.

```python
from lite3.sdk import ManagedClient, default_sync_startup_hook

def require_dog_control(robot):
    default_sync_startup_hook(robot)
    dog = robot.get_dog_status()
    if not dog.motion_enabled:
        raise RuntimeError("Dog control is unavailable.")

with ManagedClient("http://192.168.1.103:8080", startup_hook=require_dog_control):
    print("Startup finished")
```

If a hook fails, the client closes and passes the exception to the caller. The body of the `with` block stays unexecuted. Any commands the hook already sent can still affect the robot. Keep motion commands in the main program so you can check the startup result first.

For scripts that still use `await` with `ManagedClient`, see [Synchronous observation changes](sdk-cli.md#synchronous-observation-changes).

## Default hook source

The [two default functions](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/sdk/managed/_startup.py) show which calls produce each line of the report. Use them as a starting point if you want to print only selected fields.

# Python SDK and command-line reference

## Choose an interface

| Interface | Use |
| --- | --- |
| `AsyncManagedClient` | Await actions and read state from an asynchronous Python program. |
| `ManagedClient` | Run actions from synchronous Python code. Its observation methods are awaitable. |
| `DevClient` | Control the lease, requests, and operation polling directly. |
| `lite3-control` | Read status or send supported commands from a terminal. |

Start with `AsyncManagedClient` for Python actions. It handles control ownership, renewal, and cleanup. See the [low-level client guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#low-level-lifecycle-control) for direct lifecycle control.

## Connect a Python client

Replace the URL with your service address. A tunnel opened with the default local port uses `http://127.0.0.1:18080`.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        status = await robot.get_status()
        print("Environment:", status.environment)
        print("Control mode:", status.mode)

asyncio.run(main())
```

The context closes the client when the block ends. A status read does not take control of the robot. For connection setup, see [Set up an SSH tunnel](index.md#set-up-an-ssh-tunnel).

## Run actions and read results

Use `await robot.run(action)` for one action. Use `await robot.run_sequence(actions, policy="completed_only")` for a sequence. The result has a `phase`, `reason`, and `cleanup_error`. A sequence also has `results`, which contains the attempted steps.

```python
result = await robot.run(action)
if result.phase != "completed":
    raise RuntimeError((result.phase, result.reason, result.cleanup_error))
```

Use this fragment inside an `async with AsyncManagedClient(...)` block after you define `action`. Complete examples are in [Move and turn](dog.md#move-and-turn) and [Set absolute targets](arm.md#set-absolute-targets).

!!! caution "Read uncertain results"
    Examine `timed_out`, `unknown`, and `commanded_unverified` results. A cleanup error can also make the outcome uncertain. Examine the robot and available result data before a new action.

## Read state during an action

Observation methods do not take a control lease. They can run while an action is active. This example reads dog and arm state:

```python
import asyncio
from lite3_dev_server import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        dog, arm = await asyncio.gather(robot.get_dog_status(), robot.get_arm_state())
        print("Dog feedback:", dog.feedback)
        print("Arm observed:", arm.observed)
        print("Arm values:", arm.position_deg)

asyncio.run(main())
```

The arm transport can make a read wait behind an arm operation. `get_arm_state()` reads a sample. `get_arm_status()` returns metadata and cached feedback from the status snapshot.

## Command-line examples

Read status without taking control:

```bash
lite3-control --url http://127.0.0.1:18080 status
```

Validate a forward command without connecting to the service:

```bash
lite3-control --url http://127.0.0.1:18080 --transport real dog forward --duration 1 --dry-run
```

When the robot and work area are ready, use the full `--execute` flag to send the command:

```bash
lite3-control --url http://127.0.0.1:18080 --transport real dog forward --duration 1 --execute
```

!!! warning "Motion command"
    The last command can move the robot. Read [Before motion](dog.md#before-motion) first. Make sure a physical stop works without the service.

The command prints JSON to standard output. Diagnostics go to standard error. `--dry-run` validates the input. It does not show that the robot is ready or that it will move. Run `lite3-control --help` for more commands.

## Errors and logs

A managed result can contain a `reason` and `cleanup_error`. SDK connection and server errors can raise `DevClientError`. Camera reads can raise `CameraClientError` or `CameraFrameUnavailable`.

To see HTTP request events, configure the SDK logger:

```python
import logging
from lite3_dev_server import configure_logging

configure_logging(level=logging.DEBUG)
```

Warnings and errors go to standard error by default. Set `NO_COLOR=1` to disable terminal colors. For connection errors, see [Encountering problems](troubleshooting.md).

# Python SDK and command-line reference

## Choose an interface

| Interface | Use |
| --- | --- |
| `AsyncManagedClient` | Await actions and read state from an asynchronous Python program. |
| `ManagedClient` | Run actions and read state from synchronous Python code. |
| `DevClient` | Control the lease, requests, and operation polling directly. |
| `lite3-control` | Read status or send supported commands from a terminal. |

Start with `AsyncManagedClient` for Python actions. It handles control ownership, renewal, and cleanup. Its [startup hook](startup-hook.md) prints dog status, arm status, and camera sources when you enter the context. See the [low-level client guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#low-level-lifecycle-control) for direct lifecycle control.

## Python imports

The public SDK exports clients, actions, and records from `lite3.sdk`:

```python
from lite3.sdk import ArmTargets, AsyncManagedClient, Deg
```

You can also import from the modules that own these types:

```python
from lite3.sdk.angles import Deg
from lite3.sdk.managed.async_client import AsyncManagedClient
from lite3.sdk.records.arm import ArmTargets
```

!!! note "Updating an existing program"
    Change imports that use `lite3_dev_server` to `lite3.sdk`. Update the mypy plugin path to `lite3.sdk.mypy_plugin`. Replace dog speed levels with numeric action speeds. Arm speeds must be greater than 0 and less than 360 degrees per second. The former `BaseAngle`, `JointAngle`, `HandAngle`, `ArmSpeed`, and `ArmSpeedDegrees` aliases are removed. Update the SDK, service, browser assets, and deployment tools together for control protocol 10. See [Dog speed and mode](dog.md#speed-and-mode) and [Static checking](arm.md#static-checking).

!!! note "Managed action migration"
    Managed posture, autonomous mode, adaptive elasticity, standing hold, and crawl-height commands now use `run`. Replace calls such as `robot.stand_up_if_not()` with `robot.run(DogPosture("standUpIfNot"))`. Change `robot.toggle_crawl()` to `robot.run(ToggleCrawl())`. Use `SetAutonomous`, `SetAdaptiveElasticity`, and `SetHolding` for the other commands. `DevClient` keeps its direct methods. See [Dog control](dog.md#stand-up-and-lie-down) and [Adaptive elasticity](arm.md#set-adaptive-elasticity).

!!! note "Synchronous observation migration"
    `ManagedClient` observation methods now return their records directly. Remove `await` from these calls. `AsyncManagedClient` observations remain awaitable. See [Startup hooks](startup-hook.md#synchronous-observation-changes).

## Connect a Python client

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        status = await robot.get_status()
        print("Environment:", status.environment)
        print("Control mode:", status.mode)

asyncio.run(main())
```

The context closes the client when the block ends. This example skips startup and reads status without taking control of the robot. For connection setup, see [Set up an SSH tunnel](index.md#set-up-an-ssh-tunnel).

!!! note "Control-read retries"
    The Python clients retry a control read once after a transport failure. This includes arm state and operation status reads. Set `read_retries=0` to disable retries, or use a higher non-negative integer to permit more retries. Each attempt has its own request timeout. Preparation, action, cleanup, and explicit wait deadlines still apply. Commands and lease requests are sent once. HTTP rejections and invalid responses are returned without a retry. Camera reads use a separate transport.

## Run actions and read results

Use `await robot.run(action)` for one action. Its result has a `phase`, `reason`, and `cleanup_error`.

```python
result = await robot.run(action)
if result.phase != "completed":
    raise RuntimeError((result.phase, result.reason, result.cleanup_error))
```

Use this fragment inside an `async with AsyncManagedClient(...)` block after you define `action`. Complete examples are in [Move and turn](dog.md#move-and-turn) and [Set absolute targets](arm.md#set-absolute-targets).

Use `await robot.run_sequence(actions)` for a sequence. `DogPosture`, `SetAutonomous`, `SetAdaptiveElasticity`, and `ToggleCrawl` can be sequence steps. Use `SetHolding` with `run` to control the lease across actions. See [Keep the dog standing](dog.md#keep-the-dog-standing).

### Action timeouts

Each action, including `SetHolding`, accepts a positive, finite `timeout` in seconds. It defaults to 30. Put this value on the action when you migrate calls that passed a timeout to `run` or `run_sequence`. Sequences have no overall deadline. Both managed clients accept separate `preparation_timeout` and `cleanup_timeout` settings. Each defaults to 30 seconds.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient(
        "http://192.168.1.103:8080", preparation_timeout=15, cleanup_timeout=20
    ) as robot:
        result = await robot.run(DogAction("forward", duration=1, timeout=3))

asyncio.run(main())
```

Preparation starts again for each step. It covers waiting for a lease, readiness, and the first arm feedback read. Each release or stop recovery has a cleanup budget. A preparation timeout before submission records `timed_out` with no action ID. When an ID is already known, the client keeps it and the available evidence. A lost submission reply can leave the outcome unknown.

### Sequence policies

The policy selects which action results let a sequence continue. Import `Allow`, `Disallow`, and these flags from `lite3.sdk`:

| Flag | Action result |
| --- | --- |
| `COMPLETED` | `completed` |
| `FAILED` | `failed` |
| `TIMED_OUT` | `timed_out` |
| `COMMANDED_UNVERIFIED` | `commanded_unverified` |
| `FAULT` | `fault` |
| `CANCELLED` | `cancelled` |

Combine flags with `|`. For example, `Allow(COMPLETED | COMMANDED_UNVERIFIED)` continues after either selected result. `Disallow(FAILED | TIMED_OUT)` stops after either selected result. To continue only after `completed`, use `Allow(COMPLETED)`.

The default is `Disallow(CANCELLED | FAULT)`. It permits `completed`, `commanded_unverified`, `failed`, and `timed_out`. After a timeout the client completes required stop recovery before it prepares the next step. Cancellation, uncertain ownership, or unresolved cleanup can prevent continuation.

### Sequence results

`SequenceResult.status` reports the sequence outcome. Its value is a `SequenceStatus` member:

| Status | Meaning |
| --- | --- |
| `FINISHED` | Every action result passed the policy and cleanup succeeded. |
| `STOPPED_BY_POLICY` | An action result stopped the sequence under its policy. |
| `INTERRUPTED` | The sequence was cancelled. |
| `TIMED_OUT` | A time limit interrupted execution. Check the stage in the reason and the step trace. |
| `FAILED` | An execution failure stopped the sequence. |
| `INDETERMINATE` | The sequence outcome is uncertain. |

`SequenceResult.trace` contains one entry for each requested action, in order. An entry is `None` when the client has no result for that action. `results` contains the recorded action results. Each action result has its own `phase`, `reason`, and available evidence. See the [sequence example](dog.md#action-sequences).

!!! caution "Read uncertain results"
    Examine `timed_out`, `unknown`, `commanded_unverified`, and `failed` action results. A cleanup error can also make the sequence outcome uncertain. Examine the robot and available result data before a new action.

## Arm tolerance settings

Arm completion tolerance starts at `Deg(5)`. Import these functions from `lite3.sdk` to read or change the default:

| Function | Use |
| --- | --- |
| `get_default_tolerance()` | Read the current process's default as a `Deg` or `Rad` value. |
| `set_default_tolerance(value)` | Set a finite, nonnegative angle for new action objects and later direct client calls. |

Existing action objects keep their tolerance. An explicit `tolerance=` argument takes precedence. See [Set completion tolerance](arm.md#set-completion-tolerance) for examples and the scope of the setting.

## Read state during an action

Observation methods do not take a control lease. They can run while an action is active. This example skips startup and reads dog and arm state:

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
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
lite3-control --url http://192.168.1.103:8080 status
```

When the robot and work area are ready, use the full `--execute` flag to send the command:

```bash
lite3-control --url http://192.168.1.103:8080 --transport real dog forward --duration 1 --execute
```

!!! warning "Motion command"
    The last command can move the robot. Read [Before motion](dog.md#before-motion) first. Make sure a physical stop works without the service.

The command prints JSON to standard output. Diagnostics go to standard error. Run `lite3-control --help` for more commands. You can also run the CLI with `python -m lite3.sdk`.

For `arm action` and `arm jog`, `--tolerance` uses the unit selected by `--unit deg` or `--unit rad`. For example, `--unit deg --tolerance 2` selects a 2° tolerance. An omitted `--tolerance` uses 5° with either unit setting. See [R5 arm control](arm.md#before-hardware-motion) before sending arm commands.

For arm targets and jogs, `--action-timeout 8` gives the server 8 seconds after its first fresh feedback read. The default is 30 seconds. The CLI normally waits through the server’s final read. Set `--wait-timeout` to cap how long the CLI waits for an operation. A shorter wait can end before a result is available. The CLI then starts lease cleanup. The separate `--timeout` limits each HTTP request and defaults to 2 seconds.

## Errors and logs

A managed result can contain a `reason` and `cleanup_error`. SDK connection and server errors can raise `DevClientError`. Camera reads can raise `CameraClientError` or `CameraFrameUnavailable`.

By default, SDK logs use Rich and go to standard error. The default level is INFO. This includes the [default startup notice](startup-hook.md#default-startup). Set the level to WARNING or higher to filter INFO messages.

To see HTTP request events, configure the SDK logger:

```python
import logging
from lite3.sdk import configure_logging

configure_logging(level=logging.DEBUG)
```

The default color setting detects terminal support and honors `NO_COLOR=1` and `TERM=dumb`. Pass `color=False` to `configure_logging` to disable colors, or `color=True` to enable them. An explicit `color` setting takes precedence over the environment.

!!! note "Queued logs"
    SDK logs are delivered in the background. Call `flush_logging(timeout=1.0)` from `lite3.sdk` to wait up to one second for queued records. It returns `True` when processing finishes and `False` when the timeout expires. Delivery is best effort; a full queue can drop records.

For connection errors, see [Encountering problems](troubleshooting.md).

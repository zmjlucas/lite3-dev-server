# Python SDK and command-line reference

## Choose an interface

| Interface | Use |
| --- | --- |
| `AsyncManagedClient` | Await actions and read state from an asynchronous Python program. |
| `ManagedClient` | Run actions and read state from synchronous Python code. |
| `DevClient` | Control the lease, requests, and operation polling directly. |
| `lite3-control` | Read status or send supported commands from a terminal. |

Start with `AsyncManagedClient` for Python actions. It handles control ownership, renewal, and cleanup. Its [startup hook](startup-hook.md) prints dog status, arm status, and camera sources when you enter the context. See the [low-level client guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#low-level-lifecycle-control) for direct lifecycle control.

## Upgrade to 0.13.0

[Install the SDK and deploy the matching service](index.md#how-to-install). Reload the browser console after restart. The deployment tools can reserve idle control on a running `0.12.0` service for the upgrade. Use the new service for SDK calls.

| Previous interface | Change for 0.13.0 |
| --- | --- |
| `DevClient(url, target=None)` | Use `DevClient(url)`. The client checks the hardware target and [current control state](#check-readiness-with-devclient) automatically. |
| `stand()` or `POST /api/dog/stand` | Use `stand_up()` or `POST /api/dog/stand-up`. Use [conditional stand-up](dog.md#stand-up-and-lie-down) if the dog may already be standing. |
| `--transport real` | Remove this option. Keep the full `--execute` flag for motion and reset. |
| `/control` or the `--console` launcher option | Open the [browser console](browser-console.md) at `/`. Use `lite3-launcher view` without a page selector. |
| `POST /capture` followed by `GET /frames/{id}` | Use one [named camera read](cameras.md#camera-http-requests) with `POST /frame/read`. |
| `position_deg` on arm status | Read `position_deg` from an [observed arm state](arm.md#read-arm-feedback) or a cached feedback sample. |
| `ArmDiagnosticOperation` | Check `operation.kind` before reading [target or elasticity evidence](arm.md#read-the-result). |
| `ArmCommissioning` | For a read-only gateway, check `arm.connected`, `arm.reconnect_required` and `arm.closed`. |
| Diagnostic jog limits | Check `arm.capabilities.joints` when capabilities are available. Apply the [joint and speed limits](arm.md#joint-and-speed-limits) to the requested motion. |

The base package includes the command-line tools. Use `python -m pip install .` from a checkout. Remove the `[tools]` extra from installation scripts.

## Python imports

The public SDK exports clients, actions, and records from `lite3.sdk`.

```python
from lite3.sdk import ArmTargets, AsyncManagedClient, Deg
```

You can also import these types from their SDK modules.

```python
from lite3.sdk.angles import Deg
from lite3.sdk.managed.async_client import AsyncManagedClient
from lite3.sdk.records.arm import ArmTargets
```

!!! note "Updating an existing program"
    Change imports that use `lite3_dev_server` to `lite3.sdk`. Update the mypy plugin path to `lite3.sdk.mypy_plugin`. Replace dog speed levels with numeric action speeds. Arm speeds must be greater than 0 and less than 360 degrees per second. The former `BaseAngle`, `JointAngle`, `HandAngle`, `ArmSpeed`, and `ArmSpeedDegrees` aliases are removed. See [Dog speed and mode](dog.md#speed-and-mode) and [Static checking](arm.md#static-checking).

!!! note "Managed action migration"
    Managed posture, autonomous mode, adaptive elasticity, standing hold, and crawl-height commands use `run`. Replace calls such as `robot.stand_up_if_not()` with `robot.run(DogPosture("standUpIfNot"))`. Change `robot.toggle_crawl()` to `robot.run(ToggleCrawl())`. Use `SetAutonomous`, `SetAdaptiveElasticity`, and `SetHolding` for the other commands. See [Dog control](dog.md#stand-up-and-lie-down) and [Adaptive elasticity](arm.md#set-adaptive-elasticity).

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

### Check readiness with DevClient

`DevClient(url)` uses `target="hardware"`. Read `status.mode` to distinguish `hardware`, `readonly` and `disabled` services. Use `preflight("acquire")` to check whether control is available without taking a lease.

```python
from lite3.sdk import DevClient

with DevClient("http://192.168.1.103:8080") as robot:
    decision = robot.preflight("acquire")
    print("Ready to acquire:", decision.ok)
    for reason in decision.reasons:
        print(reason.code, reason.message)
```

Pass `status=state` to check a snapshot you already have. This avoids a new request. A successful check leaves control available to other clients.

When you call `acquire()`, the client checks status before the request and checks the returned lease and status again. If it rejects the response, it tries to release that lease. Before each direct motion request, the client reads fresh status and checks ownership, device readiness and limits. If the lease has expired, acquire a new lease before further motion.

!!! note "A busy lease"
    A local check can raise `PreflightError` before the client sends a command. Read `error.result.reasons` for codes such as `lease_busy` or `deployment_reserved`. If another client acquires control after the check, the service can reject the request with HTTP `409`. Catch `PreflightError` before its parent class, `DevClientError`.

## Action verification

**Strict mode is the default.** If the service sends a command and a required check fails, a managed client stops and raises `VerificationError`. In relaxed mode the client logs a warning and can continue. The result keeps the failed check and any available measurements.

To select relaxed mode for a show or competition, set the default at program startup.

```python
import lite3.sdk as sdk

sdk.set_default_strict(False)
print(sdk.get_default_strict())  # False
```

Call `sdk.set_default_strict(True)` to restore strict mode. The setting applies to all SDK clients in this Python process. Each `run()` or `run_sequence()` call reads it once. Changing the setting during a sequence affects the next execution. Other Python processes keep their own settings. The CLI starts in strict mode. The [browser console](browser-console.md) displays the operation and its feedback.

### When a managed action can continue

For `run()`, “continue” means the call returns the action result. For `run_sequence()`, the client can start the next step if it still has control and the required cleanup succeeded.

| What happened | Strict | Relaxed |
| --- | --- | --- |
| The action completed or the service verified that it could skip a redundant command. | Continue. | Continue. |
| The service sent a mode or height command with no supported readback. | Continue with `commanded_unverified`. | Continue with `commanded_unverified`. |
| The service sent the full command. The arm missed its target or the final arm or posture reading was unavailable. | Raise `VerificationError`. | Warn and continue. Keep the original step result. |
| Standing feedback is missing before a managed walk or turn. | Block the movement and raise `ExecutionError`. | Warn and allow preparation without a posture toggle. |
| The service lacks an input required to construct the command, such as the current angle for a jog. | Raise `ExecutionError`. | Stop and return the failure. |
| Delivery is uncertain, a trajectory is incomplete, or a timed movement ends early. | Raise `ExecutionError`. | Stop and return the failure. |
| Fresh feedback confirms loss of balance during ordinary dog movement. | Stop and raise `ExecutionError`. | Stop and return `ReasonCode.DOG_UNBALANCED` in the result. |
| Required release or stop recovery fails. | Raise `CleanupError`. | Raise `CleanupError`. |

Both modes enforce parameter limits, device availability, lease ownership, cancellation and emergency stop. Invalid inputs can raise `ValueError` before execution. The SDK never replays an uncertain motion request.

See [Dog feedback during movement](dog.md#feedback-during-movement) and [Starting position for arm commands](arm.md#starting-position-for-arm-commands) for the checks that depend on the action.

!!! note "Programs with sequence policies"
    Remove `Allow`, `Disallow`, the outcome flags and the `policy=` argument from existing sequences. Use `run_sequence(actions)`. Replace checks for `STOPPED_BY_POLICY` with checks of [sequence status and reason](#sequence-results). Both modes stop on a preparation timeout.

## Run actions and read results

Use `await robot.run(action)` with `AsyncManagedClient`. With `ManagedClient`, call `robot.run(action)` directly. Each returns an `ActionResult`. Read `phase` for the outcome, `reason_code` for program logic and `reason` for a description. The result also keeps the available action ID, status and arm operation.

This helper reports the evidence from a failed call and lets the caller handle the exception.

```python
import lite3.sdk as sdk

async def run_one(robot, action):
    try:
        return await robot.run(action)
    except (sdk.VerificationError, sdk.ExecutionError, sdk.CleanupError) as error:
        result = error.result
        if isinstance(result, sdk.ActionResult):
            print(result.action_id, result.phase, result.reason_code, result.reason)
        raise
```

For a sequence, use `await robot.run_sequence(actions)`. The same exceptions carry a `SequenceResult` in `error.result`. Use `SetHolding` only with `run()`. See [Keep the dog standing](dog.md#keep-the-dog-standing) and [Action sequences](dog.md#action-sequences).

!!! note "Direct requests"
    `DevClient` uses the process setting at submission. `check_preflight()` and `DevClient.preflight()` apply the current setting to a status snapshot. The service checks live state again. With `DevClient` you manage the lease and read the operation records yourself. For example, `wait_arm_operation()` returns the terminal operation with its original phase. A later change to the default leaves that outcome unchanged.

### Action timeouts

Each action accepts a positive, finite `timeout` in seconds. Set it on the action object. The default is 30 seconds. A sequence has no overall deadline. Both managed clients also accept `preparation_timeout` and `cleanup_timeout`. Each defaults to 30 seconds.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient(
        "http://192.168.1.103:8080", preparation_timeout=15, cleanup_timeout=20
    ) as robot:
        result = await robot.run(DogAction("forward", duration=1, timeout=3))
        print(result.phase, result.reason_code)

asyncio.run(main())
```

Preparation starts again for each step. It covers lease acquisition, readiness and the initial arm read. A preparation timeout can produce a `timed_out` result without an action ID. Once the ID is known, the client keeps it through cleanup. Each release or stop recovery has its own cleanup budget.

An [arm deadline](arm.md#set-completion-tolerance) starts a final position check. A complete target write can still pass this check. Delivery of only part of a trajectory stops the sequence in both modes.

### Sequence results

Read `SequenceResult.status` first. The optional `reason_code` explains why the sequence stopped. Each entry in `trace` corresponds to one requested step. A `None` entry means the client has no result for that step. Use `results` when you want only the recorded steps.

| `SequenceStatus` | Meaning |
| --- | --- |
| `FINISHED` | The sequence reached the end. In relaxed mode a step can still have a failed check. |
| `INTERRUPTED` | The sequence was cancelled. |
| `TIMED_OUT` | A time limit stopped execution. Check the stage and the trace. |
| `FAILED` | A required check or an execution failure stopped the sequence. |
| `INDETERMINATE` | The client could not establish the outcome. |

For example, if the hand missed its target in the first of two steps, strict mode raises `VerificationError`. The trace contains the failed action and `None`. In relaxed mode the second step can run. If it completes, the sequence can report `FINISHED` while `trace[0].phase` is still `"failed"`.

!!! caution "Check the evidence before you resume"
    A lost reply can leave the delivery of a command uncertain. Examine the available results and the robot before issuing another command. A `CleanupError` can carry a completed step if release failed later. See [Troubleshoot a stopped sequence](troubleshooting.md#troubleshoot-a-stopped-sequence).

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
        if arm.observed:
            print("Arm values:", arm.position_deg)

asyncio.run(main())
```

The arm transport can make a read wait behind an arm operation. `get_arm_state()` reads a sample. `get_arm_status()` returns metadata and cached feedback from the status snapshot.

## Command-line examples

Read status without taking control:

```bash
lite3-control --url http://192.168.1.103:8080 status
```

Motion and emergency stop reset require the full `--execute` flag. The CLI checks hardware control mode before it acquires a lease.

!!! warning "Motion command"
    The next command can move the robot. Read [Before motion](dog.md#before-motion) first. Make sure a physical stop works without the service.

```bash
lite3-control --url http://192.168.1.103:8080 dog forward --duration 1 --execute
```

The command prints JSON to standard output. Diagnostics go to standard error. Run `lite3-control --help` for more commands. You can also run the CLI with `python -m lite3.sdk`.

For `arm action` and `arm jog`, `--tolerance` uses the unit selected by `--unit deg` or `--unit rad`. For example, `--unit deg --tolerance 2` selects a 2° tolerance. An omitted `--tolerance` uses 5° with either unit setting. See [R5 arm control](arm.md#before-hardware-motion) before sending arm commands.

For arm targets and jogs, `--action-timeout 8` gives the server 8 seconds after its first fresh feedback read. The default is 30 seconds. The CLI normally waits through the server’s final read. Set `--wait-timeout` to cap how long the CLI waits for an operation. A shorter wait can end before a result is available. The CLI then starts lease cleanup. The separate `--timeout` limits each HTTP request and defaults to 2 seconds.

## Errors and logs

Verification messages are enabled by default on `lite3.sdk.diagnostics`. The SDK uses Rich to write to standard error. The default log level is `INFO`. Each verification message includes the available measurements and, for a multi-step sequence, the step number. Reading the same result again does not repeat the message. A missing standing sample can trigger a warning before a dog batch starts.

| Level | What you can see |
| --- | --- |
| `ERROR` | A check blocked a command, execution stopped, or cleanup failed. |
| `WARNING` | The client can continue despite missing feedback or a missed target. The arm controller can also report movement at the deadline. |
| `INFO` | A redundant arm command was skipped, or the [default startup hook](startup-hook.md#default-startup) ran. |
| `DEBUG` | HTTP requests, polling and commands whose effects have no supported readback. |

These example messages come from two separate sequences. The first continues after a measured miss. The second stops before the next two movements.

```text
WARNING  ArmAction [1/2] hand target 6°, measured 0°, tolerance 5°. Continuing with strict=False.
ERROR    DogAction [2/4] Dog lost balance. Execution stopped. The next 2 steps were not sent.
```

Use `configure_logging()` to change the output. This example keeps warnings and errors. Use `logging.DEBUG` to include HTTP events. The log level has no effect on verification.

```python
import logging
from lite3.sdk import configure_logging

configure_logging(level=logging.WARNING)
```

You can also filter just the verification messages with Python logging. For example, `logging.getLogger("lite3.sdk.diagnostics").setLevel(logging.ERROR)` keeps verification errors and hides warnings on that logger.

Connection and server errors can raise `DevClientError`. The three [managed exceptions](#run-actions-and-read-results) also inherit from `DevClientError`. Catch them first if you need the attached result. Camera reads can raise `CameraClientError` or `CameraFrameUnavailable`.

The default color setting detects terminal support and honors `NO_COLOR=1` and `TERM=dumb`. Pass `color=False` to `configure_logging` to disable colors, or `color=True` to enable them. An explicit `color` setting takes precedence over the environment.

!!! note "Queued logs"
    The SDK sends logs to handlers in the background. Call `flush_logging(timeout=1.0)` from `lite3.sdk` to wait up to one second for queued records. It returns `True` when processing finishes and `False` when the timeout expires. A full queue can drop records. Use `reason_code` and the step trace for program decisions.

For connection errors, see [Encountering problems](troubleshooting.md).

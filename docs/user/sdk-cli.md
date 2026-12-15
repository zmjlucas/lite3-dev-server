# Python SDK and command-line reference

## Choose an interface

| Task | Interface |
| --- | --- |
| Run actions from an `asyncio` program | `AsyncManagedClient`. Open it with `async with` and use `await` for calls. |
| Write a script that waits for each call to finish | `ManagedClient`. Open it with `with` and call its methods directly. |
| Manage control ownership yourself or [switch the speaker](speakers.md) | [`DevClient`](#check-readiness-with-devclient) |
| Read cameras from a synchronous program | [`CameraClient`](cameras.md#shared-camera-selection) or `ManagedClient` |
| Inspect status or send one command from a terminal | [`lite3-control`](#command-line-examples) |

Start with a managed client for [dog](dog.md) or [arm](arm.md) actions. It requests control, keeps the lease active during the action and releases it afterward. The dog and arm share that lease, so only one client can control them at a time.

## Connect a Python client

[Install the SDK and choose a service address](index.md#how-to-install). This example reads the service mode and shows whether a client holds control.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        status = await robot.get_status()
        print("Control mode:", status.mode)
        print("Control in use:", status.lease_active)

asyncio.run(main())
```

For the same check in a synchronous program, use `ManagedClient`.

```python
from lite3.sdk import ManagedClient

with ManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
    status = robot.get_status()
    print("Control mode:", status.mode)
    print("Control in use:", status.lease_active)
```

Motion requires `hardware` mode. When `lease_active` is true, another operator may have control. These status calls leave ownership unchanged. The context closes the client when the block ends. Omit `startup_hook=None` to see the [default startup report](startup-hook.md).

### Python imports

Import public classes and functions from `lite3.sdk`. The examples use `import lite3.sdk as sdk` when they need several types. For a single client, you can import it directly as shown above.

## Run actions and read results

Pass one action to `run()` or an ordered list to [`run_sequence()`](#sequence-results). Wait for one call to finish before starting another on the same client. You can [read status](#read-state-during-an-action) while it runs.

!!! warning "The dog can stand up"
    The following example requests two seconds of standing. [Clear the work area and prepare an independent stop](dog.md#before-motion) before you run it.

```python
import asyncio
import lite3.sdk as sdk

async def main():
    async with sdk.AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        try:
            result = await robot.run(sdk.StandStill(duration=2))
        except (sdk.VerificationError, sdk.ExecutionError, sdk.CleanupError) as error:
            print("Action error:", error)
            if isinstance(error.result, sdk.ActionResult):
                print(error.result.phase, error.result.reason_code, error.result.reason)
            raise
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

`run()` returns an `ActionResult`. A managed exception carries the available result in `error.result`. For example, the dog can complete both seconds of standing and then fail to release control. In that case `CleanupError.result` can still show `phase="completed"`.

| Field | How to use it |
| --- | --- |
| `phase` | Check the outcome. For example, `completed` means a step passed its completion criteria. `commanded_unverified` means the service sent the command and lacks confirmation of its effect. |
| `reason_code` | Compare it with a `ReasonCode` member in your program. Even a completed step can have a reason code. |
| `reason` | Display the explanation to the operator when one is available. |
| `action_id` | Use the ID to look up a retained [dog action or arm operation](#read-state-during-an-action). A failure during preparation can leave this field empty. |
| `status` and `operation` | Inspect the available service snapshot or [arm operation](arm.md#read-the-result). Either field can be `None`. |

### Sequence results

The [walk and turn example](dog.md#action-sequences) shows how to inspect a `SequenceResult`. Read `status` first. When a sequence stops early, `reason_code` and `reason` describe the interruption.

| `SequenceStatus` | Meaning |
| --- | --- |
| `FINISHED` | The client reached the end. In relaxed mode, check each step for warnings or a missed target. |
| `INTERRUPTED` | The sequence was cancelled. |
| `TIMED_OUT` | A time limit expired. Look for `PREPARATION_TIMEOUT` or `ACTION_TIMEOUT`. |
| `FAILED` | A failed check or command stopped execution. |
| `INDETERMINATE` | The outcome is uncertain. Check the robot and the last available status before you send another command. |

`trace` has one entry for each requested step, in order. A `None` entry means the client has no result for that step. For example, if the second step fails during preparation, `trace[1]` can contain a result with `action_id=None`. The remaining entries are `None`. Use `results` to iterate over recorded steps only.

A managed exception from `run_sequence()` carries the sequence in `error.result`. See [Troubleshoot a stopped sequence](troubleshooting.md#troubleshoot-a-stopped-sequence) to decide where to resume.

## Action verification

**Strict mode is the default.** A managed client raises `VerificationError` when the service sends a complete command and a required check fails. It raises `ExecutionError` when it cannot carry out the command or establish delivery. A failure to release control or finish stop recovery raises `CleanupError` in either mode.

### When a managed action can continue

With `run()`, continuing means the call returns its result. With `run_sequence()`, the client can start the next step if it still has control and the required cleanup succeeds.

| What happened | Strict mode | Relaxed mode |
| --- | --- | --- |
| The step completed or the arm was already within tolerance. | Continue. | Continue. |
| The service sent a mode or height command that has no confirmation reading. | Return `commanded_unverified` and continue. | Same behavior. |
| After a complete command, the arm missed its goal or the service could not confirm the arm position or dog posture. | Raise `VerificationError`. | Warn and continue. Keep the failed check in the step result. |
| Standing feedback is missing before a walk or turn. | Block movement and raise `ExecutionError`. | Warn and allow preparation without switching posture. |
| A jog lacks a starting angle, delivery is uncertain or a trajectory ends early. | Raise `ExecutionError`. | Stop and return the failure. |
| The dog loses balance during a walk or turn. | Stop and raise `ExecutionError`. | Stop and return `ReasonCode.DOG_UNBALANCED`. |

Both modes enforce command limits, control ownership and emergency stop. Invalid values can raise `ValueError` when you construct an action. If you lose a reply, the SDK never repeats the motion request automatically. Check the robot before you issue another command.

### Select relaxed mode

!!! warning "Review the next step first"
    Relaxed mode can start a walk without current standing feedback. It can also start a second arm action after the first missed its target. Check that every later step is safe in those conditions.

To select relaxed mode for a program, set the default before calling `run()` or `run_sequence()`.

```python
import lite3.sdk as sdk

sdk.set_default_strict(False)
print(sdk.get_default_strict())  # False
```

Suppose the first of two steps requests a hand angle of 6° and the controller reports 0°. The difference exceeds the default 5° tolerance. Strict mode raises `VerificationError` and leaves `error.result.trace[1]` empty (`None`). In relaxed mode, the second step can run. The sequence can report `FINISHED` while `trace[0].phase` is still `"failed"`.

Call `sdk.set_default_strict(True)` to restore strict mode. The setting applies to all SDK clients in the current Python process. Each managed call reads the setting once at the start. A change during a sequence applies to later calls. A separately launched CLI starts in strict mode.

## Action timeouts

Set each limit in seconds with a positive, finite number. Each step has its own limit. The SDK sets no overall deadline for a sequence.

| Setting | Default | When it applies |
| --- | --- | --- |
| Client `preparation_timeout` | 30 s | Preparing each step, including waiting for control and the initial arm reading. |
| Action `timeout` | 30 s | Executing that action. For a timed walk, the clock starts with the first movement or zero-velocity command. |
| Client `cleanup_timeout` | 30 s | Each required release or stop recovery. |
| Client `request_timeout` | 0.5 s | One control request during a managed action. The maximum is 1 second. Observation methods such as `get_status()` and `get_arm_state()` use a separate 5-second timeout. |

For example, `sdk.DogAction("move_forward", duration=1, timeout=3)` requests one second of movement and allows three seconds for execution. To wait up to 15 seconds for another operator to release control, pass `lease_policy="wait", preparation_timeout=15` to the managed client. The default policy, `"fail"`, reports a busy lease immediately.

For an arm target or jog, the action clock starts with the first fresh reading. If a [complete target in relaxed mode](arm.md#starting-position-for-arm-commands) proceeds without that reading, the clock starts at the first target command. A final position check can finish after the deadline.

!!! note "Retries for status reads"
    Python clients retry a control read once after a connection failure. This includes arm state and operation status. Set `read_retries=0` to disable retries. Each attempt has a separate request timeout within the applicable deadline. Commands, lease requests, HTTP rejections and invalid replies receive no automatic retry. Camera requests have their own [timeout](cameras.md#save-a-camera-image).

## Arm tolerance settings

Supply `tolerance=` on an arm action to override the [default of 5°](arm.md#set-completion-tolerance). `get_default_tolerance()` returns the process default. `set_default_tolerance(value)` accepts a finite, nonnegative `Deg` or `Rad` value.

`ArmAction` and `ArmJog` store the default when you create them. `DevClient.arm_action()` and `DevClient.arm_jog()` use the current default at the time of the call if you omit `tolerance` or pass `None`. A direct HTTP request that omits the field uses 5°.

To adjust how often the SDK checks completion, use `get_default_completion_frequency()` and `set_default_completion_frequency(hz)`. The initial rate is 20 Hz. The new rate must be positive and finite.

## Read state during an action

You can run this program while another client controls the robot. It reads a service snapshot without taking a lease or starting a new arm measurement.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        status = await robot.get_status()
        print("Dog posture:", status.dog.feedback.posture)
        sample = status.arm.cached_feedback
        if sample is None:
            print("No arm sample yet.")
        else:
            print("Sample age (s):", sample.age_s)
            if sample.fresh:
                print("Joint angles (degrees):", sample.position_deg)

asyncio.run(main())
```

To read only one device, use `get_dog_status()` or `get_arm_status()`. A fresh [`get_arm_state()` request](arm.md#read-arm-feedback) can reset the controller when it opens the serial connection. It can also fail while an arm operation is active.

For a known ID, call `await robot.get_dog_action_status(action_id)` for a retained timed dog action or `await robot.get_arm_operation(action_id)` for a retained arm operation. Keep the original result if you need it after later actions.

## Command-line examples

Run `lite3-control --help` to list the commands. The same CLI is available through `python -m lite3.sdk`. Start by checking the service status.

```bash
lite3-control --url http://192.168.1.103:8080 status
```

Read the JSON on standard output. When `ok` is true, check `result.mode` and `result.lease_active`. Diagnostics go to standard error.

!!! warning "The next command can move the dog"
    Follow [Before motion](dog.md#before-motion). Clear the path to the dog's right and check that the dog is ready. Motion commands and emergency stop reset require the full `--execute` flag.

```bash
lite3-control --url http://192.168.1.103:8080 dog move_right --speed 0.1 --duration 1 --execute
```

Use any of the six [action names](dog.md#speed-and-mode) after `dog`. Specify `--duration` in seconds. If you omit `--speed`, the CLI requests 0.1 m/s for a move or 0.2 rad/s for a turn.

For `arm action` and `arm jog`, [check the arm and the target](arm.md#before-hardware-motion) first. Specify `--unit deg` or `--unit rad`. An explicit `--tolerance` uses that unit. For example, `--unit deg --tolerance 2` permits a 2° error. Omitting the option gives a 5° tolerance in either unit system.

| Option | Limit |
| --- | --- |
| `--timeout 5` | Allow up to 5 seconds per HTTP request. The default is 2 seconds and the maximum is 10 seconds. |
| `--action-timeout 8` | Allow 8 seconds for the action. The default is 30 seconds. The CLI normally waits for the final arm reading. |
| `--wait-timeout 15` | Limit the total wait for preparation and execution to 15 seconds, starting before the first status request. If time runs out, the CLI starts cleanup. |
| `--completion-frequency 10` | Check completion 10 times per second. The default is 20 Hz. |

## Errors and logs

Catch `VerificationError`, `ExecutionError`, `CleanupError` and `PreflightError` before their parent class, `DevClientError`. This lets you read `error.result` in the specific handlers. The parent also covers connection and server errors. For cameras, catch `CameraFrameUnavailable` before `CameraClientError` to [inspect camera health](cameras.md#camera-faults).

The SDK writes diagnostics to standard error at level `INFO` by default. In a sequence, `[1/2]` identifies the first of two steps. These messages illustrate two different runs.

```text
WARNING  ArmAction [1/2] hand target 6°, measured 0°, tolerance 5°. Continuing with strict=False.
ERROR    DogAction [2/4] Dog lost balance. Execution stopped. The next 2 steps were not sent.
```

The first run can continue after the missed target. In the second run, inspect the dog and [check for balance recovery](dog.md#loss-of-balance). Use `reason_code` and the sequence `trace` for program decisions. Logging runs in the background. Messages can arrive late or be lost when the queue fills.

To keep warnings and errors while hiding the startup notice and other informational messages, configure logging before you open the client.

```python
import logging
from lite3.sdk import configure_logging

configure_logging(level=logging.WARNING)
```

- Set `level=logging.DEBUG` to include HTTP requests and polling. The log level leaves verification settings unchanged.
- To filter only verification messages, use `logging.getLogger("lite3.sdk.diagnostics").setLevel(logging.ERROR)`.
- For plain text, pass `color=False`. An explicit `color` setting overrides automatic detection, `NO_COLOR=1` and `TERM=dumb`.
- In a short script, import `flush_logging` from `lite3.sdk`. Call `flush_logging(timeout=1.0)` before exit. It returns `True` if the SDK finishes processing the queued messages within one second.

## Check readiness with DevClient

Use `DevClient` when you need to control the lease and read operation results yourself. `preflight("acquire")` checks whether the service can grant control. It leaves the lease free.

```python
from lite3.sdk import DevClient

with DevClient("http://192.168.1.103:8080") as robot:
    decision = robot.preflight("acquire")
    print("Ready to acquire:", decision.ok)
    for reason in decision.reasons:
        print(reason.code, reason.message)
```

To check an existing snapshot, pass `status=state` where `state` is the result of `robot.status()`. A successful check applies to that snapshot. Another client can acquire control before your request reaches the service.

A local rejection raises `PreflightError`. Inspect `error.result.reasons` for codes such as `lease_busy` or `deployment_reserved`. A later conflict at the service can return HTTP `409`. Check [control availability](troubleshooting.md#deployment-and-upgrade-problems) again before you retry.

Before a direct motion request, call `acquire()`. Keep the lease active with `heartbeat()` while you wait. When you finish, call `release()`. If the lease expires, check the robot before you acquire a new one.

Direct requests use the verification setting in effect when you submit them. For an arm operation, `wait_arm_operation()` renews the lease by default. Check the returned phase before you submit another action. The [timed dog action example](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#timed-action-example) shows how to renew the lease yourself.

### Direct dog control

With a lease, choose the posture method that fits the [starting posture](dog.md#stand-up-and-lie-down).

| Goal | `DevClient` method |
| --- | --- |
| Stand from lying | `stand_up()` |
| Stand if needed | `stand_up_if_not()` |
| Lie down from standing | `lie_down()` |
| Lie down if needed | `lie_down_if_not()` |

After preparation, check `dog.actions_enabled`. Use `move_forward()`, `move_backward()`, `move_left()`, `move_right()`, `turn_left()` or `turn_right()` for a [timed action](dog.md#speed-and-mode). Pass `duration` and `speed` by name. For example, `state = robot.move_left(duration=1.0, speed=0.1)` starts a sideways move. Read the ID from `state.dog.action.id` and continue the heartbeats until the action ends.

For `velocity()`, prepare autonomous mode and check `dog.raw_velocity_ready`. Relaxed mode uses `dog.relaxed_velocity_ready` when feedback is missing. Velocity commands expire even while you renew the lease. If movement stops, inspect `dog.stop_reason_code`.

| Raw parameter | Range | Direction for a positive value |
| --- | --- | --- |
| `vx` | −1 to 1 m/s | Forward |
| `vy` | −0.5 to 0.5 m/s | Left |
| `yaw` | −0.3 to 0.3 rad/s | Turn right |

The [mypy plugin](arm.md#static-checking) checks literal action speeds and all three raw velocity components. The SDK checks computed values at runtime.

After `toggle_crawl()`, continue the heartbeats and read `robot.status().dog.crawl_action` until its phase changes from `running`. Here `completed` means the service sent the command. The `verified` field remains `False`. Check the [dog's height](dog.md#switch-crawl-height) before you proceed.

For JavaScript methods and HTTP routes, see [Posture functions](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#posture-functions) and the [HTTP contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract).

## Upgrade to 0.14.0

[Install the SDK and deploy the matching service](index.md#how-to-install). SDK 0.14.0 requires control protocol 14 and camera protocol 2. While control is idle, the deployment tools can upgrade a running 0.12.0 or 0.13.0 service. After restart, reload open console pages and [check the connection](index.md#check-the-connection).

| Previous use | Change for 0.14.0 |
| --- | --- |
| `forward` and `backward` | Use `move_forward` and `move_backward` in Python, CLI commands, HTTP actions, sequences and capability lookups. |
| `robot.forward(2, speed=0.1)` | Call `robot.move_forward(duration=2, speed=0.1)`. All six directional methods take keyword arguments only. |
| `robot.turn_left(0.2, 1)` | Call `robot.turn_left(speed=0.2, duration=1)`. The first positional value in the old turn methods was the speed. |
| Code that reads action names | Handle `move_left` and `move_right` in status and sequence results. Both use the `vy` axis in m/s. |

The `DogAction` constructor keeps its argument order. See [Move and turn](dog.md#move-and-turn) for a complete example.

### Changes in 0.13.0

| Previous interface | Change for 0.13.0 |
| --- | --- |
| `DevClient(url, target=None)` | Use `DevClient(url)`. The default target is `"hardware"`. |
| Direct `stand()` or `POST /api/dog/stand` | Use `DevClient.stand_up()` or `POST /api/dog/stand-up`. Use `stand_up_if_not()` if the dog may already be standing. |
| CLI `--transport real` | Remove this option. Keep `--execute` for motion and emergency stop reset. |
| `/control` or launcher `--console` | Open the [browser console](browser-console.md) at `/`. Use `lite3-launcher view` without a page selector. |
| `POST /capture` followed by `GET /frames/{id}` | Use [`POST /frame/read`](system-design.md#camera-capture). |
| `position_deg` on arm status | Read `position_deg` from an [observed state or cached sample](arm.md#read-arm-feedback). |
| `ArmDiagnosticOperation` | Check `operation.kind` for `hardware_targets` or `adaptive_elasticity`. |
| `ArmCommissioning` | In read-only mode, check `arm.connected`, `arm.reconnect_required` and `arm.closed`. |
| Diagnostic jog limits | Check `arm.capabilities.joints` when available. Apply the [joint and speed limits](arm.md#joint-and-speed-limits). |
| `[tools]` installation extra | Install the base package. It includes the command-line tools. |

### Migrate older programs

Change `lite3_dev_server` imports to `lite3.sdk` and use [`lite3.sdk.mypy_plugin`](arm.md#static-checking) for range checks. Replace `BaseAngle`, `JointAngle`, `HandAngle`, `ArmSpeed` and `ArmSpeedDegrees` with `Deg` or `Rad` values. Arm speeds must be greater than 0°/s and less than 360°/s.

For managed clients, pass actions to `run()`. For example, replace `await robot.stand_up_if_not()` with `await robot.run(sdk.DogPosture("standUpIfNot"))`. Use `ToggleCrawl`, `SetAutonomous`, `SetAdaptiveElasticity` and `SetHolding` for the corresponding settings. Replace `SetSpeed`, `set_speed()` and `get_speed()` with [numeric speeds on each dog action](dog.md#speed-and-mode).

Replace `Allow`, `Disallow`, outcome flags and `policy=` with the [verification setting](#action-verification) and `run_sequence(actions)`. Use [sequence status and reason](#sequence-results) in place of `STOPPED_BY_POLICY`.

### Synchronous observation changes

With `ManagedClient`, remove `await` from `get_status()`, `get_dog_status()`, `get_arm_status()`, `get_arm_state()`, `get_dog_action_status()` and `get_arm_operation()`. Each call blocks until it returns. Keep `await` for `AsyncManagedClient`.

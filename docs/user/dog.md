# Lite3 dog control

## Before motion

Put the robot in a clear area. Keep people and objects away from its movement path. Use a physical stop procedure that works without the service.

!!! warning "Physical stop"
    The service can send stop commands. However, its results do not show that the robot stops. Make sure you can stop the robot independently before you send motion commands.

## Read dog state

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        dog = await robot.get_dog_status()
        print("Posture:", dog.feedback.posture)
        print("Fresh feedback:", dog.feedback.fresh)
        print("Motion ready:", dog.feedback.motion_ready)
        print("Balance lost:", dog.feedback.balance_lost)
        print("Reason:", dog.feedback.reason)

asyncio.run(main())
```

`posture` can be `standing`, `lying`, or `unknown`. If feedback is missing or old, read `reason` and see [Connection faults](troubleshooting.md#connection-faults). An `unknown` posture can also occur during supported cold-start preparation.

## Stand up and lie down

Use `standUpIfNot` to stand up only when needed. If the dog is already standing, the service can skip the posture change.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogPosture

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(DogPosture("standUpIfNot"))
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

Use `DogPosture("lieDownIfNot")` for a conditional lie-down request. The service rejects `DogPosture("standUp")` and `DogPosture("lieDown")` when the dog is already in the requested posture.

For [direct control](sdk-cli.md#check-readiness-with-devclient), acquire a lease before you request a posture change. Choose the call that matches the starting posture.

| Request | Python `DevClient` | JavaScript `Lite3DevClient` | HTTP POST |
| --- | --- | --- | --- |
| Stand from lying | `stand_up()` | `stand_up(lease, seq)` | `/api/dog/stand-up` |
| Stand if needed | `stand_up_if_not()` | `stand_up_if_not(lease, seq)` | `/api/dog/stand-up-if-not` |
| Lie down from standing | `lie_down()` | `lie_down(lease, seq)` | `/api/dog/lie-down` |
| Lie down if needed | `lie_down_if_not()` | `lie_down_if_not(lease, seq)` | `/api/dog/lie-down-if-not` |

Python supplies the lease and sequence number. For JavaScript or HTTP, supply the current lease and an increasing `seq` for each motion request. See the [HTTP contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract).

!!! warning "One toggle controls both directions"
    Stand and lie use the same device command. An explicit `DogPosture` request needs enough feedback to choose the direction in both [verification modes](sdk-cli.md#action-verification). The service also recognizes the guarded first stand from legacy startup state `98`. An unknown posture alone cannot authorize a toggle.

The service allows 10 seconds for a posture transition. If it sent the toggle and cannot confirm the posture by the deadline, the step reports `commanded_unverified` with `ReasonCode.FEEDBACK_UNAVAILABLE`. A strict managed call raises `VerificationError`. In relaxed mode the client warns and can continue. The service never repeats the toggle to obtain confirmation.

## Keep the dog standing

Use `SetHolding` with `run()` to retain the control lease and maintain standing between actions.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, SetHolding

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(SetHolding(True))
        try:
            print(result.phase, result.reason_code, result.reason)
            # Run other actions here after checking the result.
        finally:
            await robot.run(SetHolding(False))

asyncio.run(main())
```

The client renews the lease while holding is enabled. It releases the lease when you disable holding or close the client. Some failed actions also release the lease. If an action leaves the dog lying down while holding remains active, the client prepares it to stand again.

For a timed stand, use `await robot.run(StandStill(duration=2))`. For a delay without a movement command, use `await robot.run(Stall(duration=2))`. Import `StandStill` and `Stall` from `lite3.sdk`.

In relaxed mode, `SetHolding(True)` and `StandStill` can report `commanded_unverified` when feedback is missing. The lease and duration rules still apply. `SetHolding(False)` and `Stall` need no posture measurement.

If a release is cancelled or reaches its deadline before it starts, holding stays active. Check the result and control status before you continue. Closing the client releases any lease it still holds.

!!! note "Check the robot"
    Holding controls the service's standing command and lease. Check the robot and its surroundings while it is active.

## Switch crawl height

Use `ToggleCrawl()` to request one switch between normal height and crawl height. Strict mode requires fresh feedback that the dog is stationary and standing. Relaxed mode permits the switch when feedback is missing. A fresh reading that shows the dog lying down still blocks the request.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, ToggleCrawl

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(ToggleCrawl())
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

Check the dog's height before you send another action. You can also use `ToggleCrawl()` with `ManagedClient`.

!!! note "Check the result"
    A successful managed call returns `commanded_unverified`. The service sent the command, and the available feedback cannot confirm the dog's height. If the result is uncertain, inspect the dog before you send another switch command.

The managed client releases control after the command unless holding is active. For explicit lease control, use `DevClient.toggle_crawl()`. Continue the lease heartbeats and read `dog.crawl_action` until its phase changes from `running`. A `completed` phase confirms that the service sent the command; `verified` remains `False`. See the [low-level client guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#low-level-lifecycle-control) for lease control.

!!! warning "Validate crawl on your robot"
    Crawl height, walking, and stopping need hardware validation. Measure the height of the complete robot, including the arm and other equipment. The effect of movement preparation and managed stop cleanup on crawl height also needs validation. Check the robot and the available clearance before it enters a low area.

## Move and turn

This example sends a command to move forward for 1 second. The managed client prepares the dog and releases control after the action.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(DogAction("forward", duration=1.0))
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

Use `backward`, `turn_left`, or `turn_right` in place of `forward`. For a turn, set `speed` in radians per second, for example `DogAction("turn_left", speed=0.2, duration=1.0)`. The duration must be greater than zero and at most 10 seconds. Turn speed is from 0 to 0.3 rad/s, inclusive.

The action timeout begins with the first movement or zero-velocity output. If the deadline cuts the movement short, the step is `timed_out`. The sequence stops in both modes.

### Feedback during movement

Strict mode requires fresh standing feedback before a walk or turn. The managed client prepares the dog to stand if it is lying down. The service continues to check feedback during movement.

In [relaxed mode](sdk-cli.md#action-verification), missing or stale feedback can leave the posture unknown. The managed client warns, skips the automatic posture toggle and can still prepare movement. A timed action can finish with `phase="completed"` and `reason_code=ReasonCode.FEEDBACK_UNAVAILABLE`. This means the requested duration elapsed with a gap in feedback.

For direct velocity control, `DevClient.velocity()` requires an active lease and a prepared autonomous drive mode. Check `dog.raw_velocity_ready` for strict mode. When relaxed mode permits missing feedback, the client checks `dog.relaxed_velocity_ready`. Velocity limits, command expiry and stop handling apply in both modes.

### Loss of balance

!!! warning "A confirmed loss of balance stops movement"
    Fresh `balanced=False` blocks or interrupts walks, turns and direct velocity commands in both modes. If movement is in progress, the service starts stop recovery and revokes the shared control lease. This can also cancel an active arm command. The service keeps `dog.feedback.balance_lost` set until fresh feedback confirms balance. Waiting for an old sample to expire cannot clear it.

For a managed action, look for `ReasonCode.DOG_UNBALANCED` in the result or in `ExecutionError.result`. After a direct velocity command stops, read `dog.stop_reason_code`. You can still read status. After cleanup, a separate R5 command can run if control is available and its own checks pass.

The balance flag alone cannot tell you whether the dog is upside down. The SDK has no automatic self-righting action. Your application decides how to handle the interruption and where to resume.

## Speed and mode

Set a numeric `speed` on each action. Forward and backward speeds are from 0 to 1 m/s, inclusive, and default to 0.1 m/s. Turn speeds are from 0 to 0.3 rad/s, inclusive, and default to 0.2 rad/s. A speed of zero holds zero velocity for the action duration.

!!! warning "Validate motion on your robot"
    Actual speed, backward motion, firmware behavior, and stopping distance require hardware validation. Start with a suitable low speed and a clear work area.

!!! note "Update existing programs"
    Replace `SetSpeed`, `set_speed()`, and `get_speed()` with a numeric speed on each forward or backward `DogAction`. Update the SDK and service together. See the [protocol contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#protocol-contract).

Use `await robot.run(SetAutonomous(True))` to send an autonomous-mode command. Import `SetAutonomous` from `lite3.sdk`. Use `False` for manual mode. The dog must be idle. Strict mode also requires current, stationary feedback. Relaxed mode can send the requested mode when posture feedback is missing. A subsequent action can select its own mode.

!!! note "`commanded_unverified`"
    The action returns `commanded_unverified` after it sends the mode command. The available feedback cannot confirm the selected mode.

## Action sequences

Consecutive dog actions can run as one batch under the same control lease. The service sends zero velocity at the end of the batch. In relaxed mode, an independent arm step can follow those writes even if a new standing sample is missing. A failed zero-velocity write stops the sequence in both modes.

The following program selects relaxed mode for a routine. It requests one second of forward movement, then a left turn. If the dog loses balance during the first step, the turn stays unexecuted. After a balance fault, the program reads status and returns control to the operator.

!!! warning "Before you run the example"
    Review [Before motion](#before-motion). In relaxed mode the routine can start even when the service cannot confirm that the dog is standing.

```python
import asyncio
import lite3.sdk as sdk

sdk.set_default_strict(False)

async def main():
    routine = [
        sdk.DogAction("forward", speed=0.1, duration=1.0),
        sdk.DogAction("turn_left", speed=0.2, duration=0.5),
    ]
    async with sdk.AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run_sequence(routine)
        for number, step in enumerate(result.trace, start=1):
            if step is None:
                print(number, "No result")
            else:
                print(number, step.phase, step.reason_code, step.reason)

        if result.reason_code == sdk.ReasonCode.DOG_UNBALANCED:
            dog = await robot.get_dog_status()
            print("Routine stopped. Check the dog.", dog.feedback)
            return
        print(result.status, result.reason_code, result.reason)

asyncio.run(main())
```

The SDK never replays the interrupted step or the remaining routine. If cleanup fails, `CleanupError.result` contains the available trace. See [Sequence results](sdk-cli.md#sequence-results) and [Errors and logs](sdk-cli.md#errors-and-logs).

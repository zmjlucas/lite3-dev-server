# Lite3 dog control

## Before motion

Put the robot in a clear area. Keep people and objects away from its movement path. Use a physical stop procedure that works without the service.

!!! warning "Physical stop"
    The service can send stop commands. However, its results do not show that the robot stops. Make sure you can stop the robot independently before you send motion commands.

The service must receive stationary, balanced feedback for posture changes and timed actions. The feedback must be no more than 0.5 seconds old. The robot must send its state to the service host on the configured UDP port. The default port is `43897`. See [Read dog state](#read-dog-state) before you start.

## Read dog state

This read does not take control of the robot. It skips the status output from the [default startup hook](startup-hook.md):

```python
from lite3.sdk import AsyncManagedClient

async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
    dog = await robot.get_dog_status()
    print("Posture:", dog.feedback.posture)
    print("Fresh feedback:", dog.feedback.fresh)
    print("Motion ready:", dog.feedback.motion_ready)
    print("Reason:", dog.feedback.reason)
```

`posture` can be `standing`, `lying`, or `unknown`. If feedback is missing or old, read `reason` and see [Connection faults](troubleshooting.md#connection-faults). An `unknown` posture can also occur during supported cold-start preparation.

## Stand up and lie down

This program sends a stand-up command. `standUpIfNot` also accepts a dog that is standing.

```python
from lite3.sdk import AsyncManagedClient, DogPosture

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run(DogPosture("standUpIfNot"))
    print(result.phase, result.reason, result.cleanup_error)
```

Use `DogPosture("lieDownIfNot")` for a conditional lie-down command. The strict actions `DogPosture("standUp")` and `DogPosture("lieDown")` return an error result if the dog is already in the target posture. Always read the result before you send a new command.

## Keep the dog standing

Use `SetHolding` to keep the client's control lease and maintain standing between actions:

```python
from lite3.sdk import AsyncManagedClient, SetHolding

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run(SetHolding(True))
    print(result.phase, result.reason, result.cleanup_error)
    if result.phase == "completed":
        # Run other actions here.
        result = await robot.run(SetHolding(False))
        print(result.phase, result.reason, result.cleanup_error)
```

The client renews the lease while holding is enabled. It releases the lease when you disable holding or close the client. Some failed actions also release the lease. If an action leaves the dog lying down while holding remains active, the client prepares it to stand again. Use `SetHolding` with `run`; it cannot be a step in `run_sequence`.

If a release is cancelled or reaches its deadline before it starts, holding stays active. Check the result and control status before you continue. Closing the client releases any lease it still holds.

!!! note "Check the robot"
    Holding controls the service's standing command and lease. Check the robot and its surroundings while it is active.

## Switch crawl height

Use `ToggleCrawl()` to request a switch between normal height and crawl height. The dog must be stationary and standing, with fresh, balanced feedback.

```python
from lite3.sdk import AsyncManagedClient, ToggleCrawl

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run(ToggleCrawl())
    print(result.phase, result.reason, result.cleanup_error)
```

Each action requests one switch. Check the dog's height before you send another action. You can also use `ToggleCrawl()` with `ManagedClient`.

!!! note "Check the result"
    A successful managed call returns `commanded_unverified`. The service sent the command, and the available feedback cannot confirm the dog's height. If the result is uncertain, inspect the dog before you send another switch command.

You can add `ToggleCrawl()` to a sequence. The default policy continues after `commanded_unverified`. Use `Allow(COMPLETED)` to stop after that result, then inspect the dog before you start another action.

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
        print(result.phase, result.reason, result.cleanup_error)

asyncio.run(main())
```

Use `backward`, `turn_left`, or `turn_right` in place of `forward`. For a turn, set `speed` in radians per second, for example `DogAction("turn_left", speed=0.2, duration=1.0)`. The duration must be greater than zero and at most 10 seconds. Turn speed is from 0 to 0.3 rad/s, inclusive.

The action timeout begins with the first movement or zero-velocity output. If the requested duration has elapsed by the deadline, the step is `completed`. Otherwise it is `timed_out`.

## Speed and mode

Set a numeric `speed` on each action. Forward and backward speeds are from 0 to 1 m/s, inclusive, and default to 0.1 m/s. Turn speeds are from 0 to 0.3 rad/s, inclusive, and default to 0.2 rad/s. A speed of zero holds zero velocity for the action duration.

!!! warning "Validate motion on your robot"
    Actual speed, backward motion, firmware behavior, and stopping distance require hardware validation. Start with a suitable low speed and a clear work area.

!!! note "Update existing programs"
    Replace `SetSpeed`, `set_speed()`, and `get_speed()` with a numeric speed on each forward or backward `DogAction`. Update the SDK and service together. See the [protocol contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#protocol-contract).

Use `await robot.run(SetAutonomous(True))` to send an autonomous-mode command. Import `SetAutonomous` from `lite3.sdk`. Use `False` for manual mode. The dog must be idle and have current, stationary feedback. A subsequent action can select its own mode.

!!! note "`commanded_unverified`"
    The action returns `commanded_unverified` after it sends the mode command. The available feedback cannot confirm the selected mode.

## Action sequences

Successful consecutive dog actions can share one control lease and run continuously. This example uses `Allow(COMPLETED)` to continue only after a completed action.

```python
from lite3.sdk import Allow, AsyncManagedClient, COMPLETED, DogAction

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run_sequence(
        [DogAction("forward", speed=0.1, duration=1.0),
            DogAction("turn_left", speed=0.2, duration=0.5)],
        policy=Allow(COMPLETED),
    )
    print("Sequence:", result.status, result.reason, result.cleanup_error)
    for step in result.trace:
        if step is not None:
            print("Step:", step.action_id, step.phase, step.reason)
```

A timeout stops the current batch and starts the server’s stop commands. When policy permits the next step, the client waits for stop recovery, acquires control again, and prepares the next action. The timed-out step stays in the trace and runs only once.

The trace has one entry for each requested action. `None` means the client has no result for that action. A cleanup error can make the sequence result uncertain even if a step completed. See [Sequence policies](sdk-cli.md#sequence-policies) and [Sequence results](sdk-cli.md#sequence-results).

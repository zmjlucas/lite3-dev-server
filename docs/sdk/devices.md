# Read feedback and operate devices

## Read feedback

Run `python feedback.py`. This example reads three status records concurrently. It uses a recent cached elbow measurement to preview a relative change locally.

```python
--8<-- "docs/sdk/examples/feedback.py"
```

| Reading | Interpretation |
| --- | --- |
| `dog.feedback.fresh` and `age_s` | Check these before using a posture estimate. Read `reason` if the sample is stale or missing. |
| `dog.feedback.balance_lost` | Stop the operation and inspect the dog if balance loss is reported. |
| `arm.cached_feedback` | The latest available sample. Check `fresh` and `moving` before using the angles. |
| `speaker.enabled` and `age_s` | The last reported setting and its age. Either can be unknown. |

For a new arm sample, use `state = await robot.arm.sample()` and check `state.observed` before reading `state.position_deg`. This request can access the serial device. For a passive monitor, use `await robot.arm.status()`.

## Move the dog

Use a [control session](control.md). Confirm the current posture before each request. A timed walk needs a standing dog. If the dog is lying down, obtain permission for a separate stand request and check feedback again.

| Operation on `control.dog` | Arguments and result |
| --- | --- |
| `stand_up()`, `lie_down()` | Change posture if required. Wait for the reported posture and check the dog. |
| `move_forward()`, `move_backward()` | Set `speed` in m/s and `duration` in seconds. Maximum speed is 1.0 m/s. |
| `move_left()`, `move_right()` | Use a positive speed up to 0.5 m/s. The method selects the direction. |
| `turn_left()`, `turn_right()` | Set the turn rate in rad/s up to 0.3 rad/s. |
| `stand_still(duration)` | Request a stationary interval in seconds. |
| `set_autonomous(enabled)` | Request a mode change. Check the reported result before movement. |
| `toggle_crawl()` | Send one toggle. A repeated request can undo the first change. Inspect an uncertain result before any further action. |

Await each call. The service and the active profile can impose tighter limits. `timeout` bounds an action. `duration` specifies the requested movement time.

### Held input

For a controller that refreshes input, call `await control.prepare_drive()` and check readiness. While the operator holds a control, send `await control.dog.velocity(vx=..., vy=..., yaw=..., ttl=...)`. Use m/s for `vx` and `vy`, rad/s for `yaw`, and seconds for `ttl`. Refresh the command before it expires. Call `await control.dog.end_drive()` on release or input loss. Profiles that limit duration require timed movements.

## Move the arm

!!! warning "Check the full path"
    Make sure the arm and gripper can move without touching people, cables or nearby equipment. Confirm the starting angles and the operator's approval before a jog. A limit check covers joint values only.

Run `python jog.py` to request a relative elbow change of +2 degrees at 5 degrees per second. The prompt identifies the requested movement. Read the returned operation to compare the target with available feedback.

```python
--8<-- "docs/sdk/examples/jog.py"
```

Use `control.arm.jog` for one relative change. For an absolute target, use `await control.arm.move_to(elbow=Deg(30), wrist=Deg(0))`. Omitted joints need a measured start. Use one angular unit throughout a command, either `Deg` or `Rad`. Speed is an angular rate per second and acceleration is an angular rate change per second.

| Joint name | Target range in degrees |
| --- | --- |
| `base` | −180 to 180 |
| `shoulder`, `elbow`, `wrist` | −90 to 90 |
| `hand` | −45 to 45 |

If the arm reports support for adaptive elasticity, `await control.arm.set_adaptive_elasticity(True)` requests the mode. The result can be `commanded_unverified`. Inspect the arm before you continue.

## Check the speaker

Use `await robot.speaker.query()` to request feedback and `await robot.speaker.status()` to read the latest sample. A query can return before the reply arrives. Compare the sample age. Use `await robot.speaker.set_enabled(True)` to switch the speaker on or `False` to switch it off. These calls use the open connection without a motion lease.

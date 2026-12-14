# R5 hardware control

The default `dist` server in `hardware` mode exposes R5 control alongside the dog. The R5 connects by USB serial to the server host, or through the optional `--arm-host` SSH worker. Both devices share the control lease, heartbeat, stop and emergency-stop lifecycle. A dog action ending, a velocity TTL expiring, a stop, a release or a lease expiry revokes that lease and cancels further arm target submissions.

R5 uses full five-joint `T=122` target messages. A `T=105` query returns joint feedback in radians; the serial worker converts the controller's `t` field to the SDK gripper field `hand` and returns all five angles in degrees. The controller's raw shoulder feedback uses the opposite sign convention to shoulder targets. The worker reverses that sign before it uses or returns the feedback. Its magnitude stays unchanged and can differ from the target. Each action or jog requests a fresh T105 sample. Omitted joints use those measured values in the full five-joint T122 command. The gateway adds a jog delta to the observed angle of the selected joint. A partial action or jog can be the first motion after startup, reconnect, or an elasticity change.

The gateway logs the joint and value when a finite feedback angle exceeds a command limit. It keeps the measured value, including in an omitted joint’s target and at the start of an interpolated trajectory. Feedback and command angles can differ for the same physical pose. An omitted joint can move. Check clearance for the whole arm.

Explicit absolute targets and resulting jog targets must be within the inclusive limits: base −180° to 180°, shoulder/elbow/wrist −90° to 90°, and hand −45° to 45°. Speed must be greater than 0°/s and less than 360°/s, or greater than 0 and less than 2π rad/s. Acceleration must be positive and finite. An arm action sends one complete target by default. Its speed and acceleration default to 10°/s and 10°/s². Use an independent physical stop procedure.

A positive base target specifies a counterclockwise angle from zero when viewed from above, as observed in a hardware test. The R5 product manual, section 5.2.2, states clockwise for a positive value and gives no viewing direction. See the [joint figure and direction note](user/arm.md#joint-names).

Set `interpolation='quintic'` to stream coordinated joint targets with a smooth start and finish. The trajectory begins at the measured pose. The server derives the planned time from the requested speed and acceleration and sends up to 20 target updates per second. The operation reports that time in `planned_duration`. Arm jogs use the same curve. A lease must remain active throughout the operation. Serial timing, firmware tracking, and actual physical motion require hardware verification.

The former `--arm-motion-profile` option has been removed. When updating an existing deployment, regenerate its service configuration and remove this option from any local systemd overrides before restarting.

## Adaptive elasticity

Use `SetAdaptiveElasticity(enabled, timeout=30)` to request the R5 manual's adaptive elasticity mode through a managed client. The Boolean argument selects the requested state. The command can run before the first five-joint action. The managed clients acquire and release control for this request.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, SetAdaptiveElasticity

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None) as robot:
        result = await robot.run(SetAdaptiveElasticity(True))
        print(result.phase, result.reason)

asyncio.run(main())
```

This example skips the default startup status output and sends the mode command explicitly. Use `False` to disable the mode. `ManagedClient.run()` provides the synchronous interface. With `DevClient`, acquire a control lease first, call `toggle_adaptive_elasticity(enabled)`, and poll `status.arm.elasticity_operation.operation_id` with `wait_arm_operation()`. The command sends the vendor's `T=112` example values: enabling uses `b=60`, `s=100`, `e=35`, `w=35`, `h=35`; disabling sends `1000` for all five values. The vendor does not specify their units, scaling, safe operating range, or behavior for each motor.

The service times the write separately from preparation. A write acknowledged before the deadline gives `commanded_unverified`. A late acknowledgement gives `timed_out` with `reason_code='action_timeout'` and `writes=1`. The sequence stops in both modes. Check the arm before you send another request. The controller's mode and physical effect remain unverified. A mode change can change holding torque and may cause the arm to move or drop. The controller can move the arm during power-on before the service sends this command; startup activation and persistence are unknown. Do not use the mode as a verified collision, stall, or thermal protection. The shoulder uses a stepper motor, while the other joints use servos.

Check the arm after a mode change. Joints can move while elasticity is active. A stopped or failed request can leave the command’s effect uncertain. The next action reads the current controller pose.

## Python SDK

```python
from lite3.sdk import ArmTargets, Deg, DevClient

with DevClient('http://192.168.1.103:8080', target='hardware') as robot:
    print(robot.status().arm)
    robot.acquire('r5-operator')
    # Supply the intended absolute values for all five joints.
    accepted = robot.arm_action(ArmTargets(base=Deg(0), shoulder=Deg(0), elbow=Deg(0), wrist=Deg(0), hand=Deg(45)),
                                speed=Deg(10), acceleration=Deg(10), timeout=10)
    operation = accepted.arm.hardware_operation
    assert operation is not None
    result = robot.wait_arm_operation(operation.operation_id)
    if result.kind == 'hardware_targets':
        print(result.phase, result.commanded_position_deg)
    if result.phase != 'completed':
        raise RuntimeError((result.phase, result.reason))
    accepted = robot.arm_jog('shoulder', delta=Deg(5), speed=Deg(2), acceleration=Deg(10))
    operation = accepted.arm.hardware_operation
    assert operation is not None
    print(robot.wait_arm_operation(operation.operation_id))
```

The SDK requires all explicitly supplied targets, speeds, and accelerations in one action to use the same `Deg(...)` or `Rad(...)` unit. The optional `tolerance` accepts either unit independently and defaults to `Deg(5)`. Use `set_default_tolerance()` and `get_default_tolerance()` to configure the current Python process; see [Set completion tolerance](user/arm.md#set-completion-tolerance). The SDK warns when a nonzero degree value has absolute magnitude below $\frac{\pi}{4}$ or a radian value has absolute magnitude above $4\pi$; `Deg(0)` does not warn. See [arm units and target examples](DEV_SERVER.md#arm-actions-and-waiting). The SDK `target='hardware'` checks the reported transport and capability before motion. `ManagedClient` and `AsyncManagedClient` also accept `ArmAction` and `ArmJog`. See [Action verification](user/sdk-cli.md#action-verification) for strict and relaxed mode. The observation console displays arm status. Use the command-line interface for arm operations.

```bash
lite3-control --url http://192.168.1.103:8080 arm action --unit deg --base 0 --shoulder 0 --elbow 0 --wrist 0 --hand 45 \
  --speed 10 --acceleration 10 --action-timeout 10 --execute
lite3-control --url http://192.168.1.103:8080 arm jog shoulder --unit deg --delta 5 --speed 2 --acceleration 10 --execute
```

These commands can move the arm. Check the work area first. The CLI renews its lease through preparation, the configured action timeout, and the final feedback read. To limit the wait, use `--wait-timeout`. A shorter wait can trigger lease cleanup before a terminal result. The separate `--timeout` limits each HTTP request. See [SDK and CLI](user/sdk-cli.md#command-line-examples).

## Operation lifecycle

Hardware target operations return an ID on acceptance. The initial fresh T105 sets `action_started=true` and starts the `timeout_s` budget. In relaxed mode a direct command for all five joints can proceed if the initial reading is unavailable. In that case the timer starts at the write. A jog, partial target or quintic trajectory always needs a starting pose. An absolute action already within tolerance keeps its write count at zero. It can complete immediately when the controller reports `move=0`. Its `commanded_position_deg` is empty. If the controller still reports movement, polling continues.

If the deadline expires before the final target write, the operation fails with `incomplete_command`. Both modes stop the sequence. After the final target write, a fresh `move=0` sample decides the result. At the deadline the server stops further trajectory writes and starts a new T105 query. It compares all five joint angles to the full final goal, including when the movement flag stays set. Each error must be at or below `tolerance_deg` for `completed`. An error above tolerance gives `failed` with `target_outside_tolerance`. A missing final reading after delivery gives `commanded_unverified` with `feedback_unavailable`. A jog goal outside its command limit also gives `failed`, before any write. A later operation can start on an available gateway with a valid lease.

The operation records `target_position_deg`, the last actual `commanded_position_deg`, `observed_position_deg`, `observed_moving`, and the number of writes. If the deadline interrupts interpolation, the last write can differ from the goal. A completed operation can still have `observed_moving=true`.

Feedback checks continue while the control lease remains active. The default SDK wait allows the final feedback read to finish after the action deadline. Completion checks target 20 Hz. Use `set_default_completion_frequency(10)` to select 10 Hz in the current Python process, or `--completion-frequency 10` for the CLI. Direct HTTP requests can set `completion_frequency` in hertz. Each query taking more than 2 seconds is stale. Inspect `reason` and `observed_position_deg` for the available evidence. Missing or invalid movement feedback and transport failures produce `fault` and require reconnect. Feedback age starts at the service's query and does not establish when the controller measured the position. Its source and physical stopping still require independent verification, and `stop_verified` remains `false`.

The worker allows up to 2 seconds for a serial reply. Managed-client observations allow 5 seconds for the request. When using `DevClient.arm_state()` or the CLI on a slow connection, set the client timeout to 5 seconds to allow time for the gateway and network transport.

The server stops admitting additional target writes after cancellation, lease expiry or shutdown. A target already admitted to the local or SSH transport can still arrive after the stop request. The service does not have a verified physical stop or hold command for this controller and reports `hold_status: unavailable` once a target has been sent. Use an independent physical stop procedure. A partial write, transport timeout or failed worker leaves the command outcome uncertain, faults the operation and requires explicit reconnect. There is no automatic motion retry.

The serial and SSH implementations, action timing, full-joint behavior, cable clearance, physical stopping and gripper response require hardware acceptance. The local tests use synthetic serial feedback and do not establish physical behavior.

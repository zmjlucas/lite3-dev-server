# R5 hardware control

The default `dist` server in `hardware` mode exposes R5 control alongside the dog. The R5 connects by USB serial to the server host, or through the optional `--arm-host` SSH worker. Both devices share the control lease, heartbeat, stop and emergency-stop lifecycle. A dog action ending, a velocity TTL expiring, a stop, a release or a lease expiry revokes that lease and cancels further arm target submissions.

R5 uses full five-joint `T=122` target messages. A `T=105` query returns joint feedback in radians; the serial worker converts the controller's `t` field to the SDK gripper field `hand` and returns all five angles in degrees. The controller's raw shoulder feedback uses the opposite sign convention to shoulder targets. The worker reverses that sign before it uses or returns the feedback. Its magnitude stays unchanged and can differ from the target. The first hardware `arm/action` requires all five absolute targets. The server sends those targets directly and remembers the last fully submitted five-target command for later actions and jogs. Omitted axes retain their last submitted targets. Restarting, reconnecting, a transport error, or an adaptive elasticity mode command clears the remembered targets, requiring another complete action.

Absolute targets and resulting jog targets must be within the inclusive limits: base −180° to 180°, shoulder/elbow/wrist −90° to 90°, and hand −45° to 45°. Speed must be greater than 0°/s and less than 360°/s, or greater than 0 and less than 2π rad/s. Acceleration must be positive and finite. An arm action sends one complete target by default. Its speed and acceleration default to 10°/s and 10°/s². Use an independent physical stop procedure.

A positive base target specifies a counterclockwise angle from zero when viewed from above, as observed in a hardware test. The R5 product manual, section 5.2.2, states clockwise for a positive value and gives no viewing direction. See the [joint figure and direction note](user/arm.md#joint-names).

Set `interpolation='quintic'` to stream coordinated joint targets with a smooth start and finish. This option requires a saved five-joint target. The trajectory begins at the last submitted targets, which may differ from the physical arm's current pose. The server derives the planned time from the requested speed and acceleration and sends up to 20 target updates per second. The operation reports that time in `planned_duration`. Arm jogs use the same curve. A lease must remain active throughout the operation. Serial timing, firmware tracking, and actual physical motion require hardware verification.

The former `--arm-motion-profile` option has been removed. When updating an existing deployment, regenerate its service configuration and remove this option from any local systemd overrides before restarting.

## Adaptive elasticity

Use `SetAdaptiveElasticity(enabled)` to request the R5 manual's adaptive elasticity mode through a managed client. The Boolean argument selects the requested state. The command can run before the first five-joint action. The managed clients acquire and release control for this request:

```python
from lite3.sdk import AsyncManagedClient, SetAdaptiveElasticity

async with AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None) as robot:
    result = await robot.run(SetAdaptiveElasticity(True))
    print(result.phase, result.reason)
```

This example skips the default startup status output and sends the mode command explicitly. Use `False` to disable the mode. `ManagedClient.run()` provides the synchronous interface. With `DevClient`, acquire a control lease first, call `toggle_adaptive_elasticity(enabled)`, and poll `status.arm.elasticity_operation.operation_id` with `wait_arm_operation()`. The command sends the vendor's `T=112` example values: enabling uses `b=60`, `s=100`, `e=35`, `w=35`, `h=35`; disabling sends `1000` for all five values. The vendor does not specify their units, scaling, safe operating range, or behavior for each motor.

The result `commanded_unverified` means the serial worker wrote the command. The controller's mode and physical effect remain unverified. A mode change can change holding torque and may cause the arm to move or drop. The controller can move the arm during power-on before the service sends this command; startup activation and persistence are unknown. Do not use the mode as a verified collision, stall, or thermal protection. The shoulder uses a stepper motor, while the other joints use servos.

A mode command clears the service's saved joint targets after transmission. Supply all five targets again before a jog or partial action. Joints can move while elasticity is active, and their physical positions can differ from saved targets at any time. Check the arm before every action. A stopped or failed request can leave the command's effect uncertain.

## Python SDK

```python
from lite3.sdk import ArmTargets, Deg, DevClient

with DevClient('http://192.168.1.103:8080', target='hardware') as robot:
    print(robot.status().arm)
    robot.acquire('r5-operator')
    # Supply the intended absolute values for all five joints.
    accepted = robot.arm_action(ArmTargets(base=Deg(0), shoulder=Deg(0), elbow=Deg(0), wrist=Deg(0), hand=Deg(45)),
                                speed=Deg(10), acceleration=Deg(10))
    operation = accepted.arm.operation
    assert operation is not None
    result = robot.wait_arm_operation(operation.operation_id, timeout=10)
    print(result.phase, result.commanded_position_deg)
    if result.phase != 'completed':
        raise RuntimeError((result.phase, result.reason))
    accepted = robot.arm_jog('shoulder', delta=Deg(5), speed=Deg(2), acceleration=Deg(10))
    operation = accepted.arm.operation
    assert operation is not None
    print(robot.wait_arm_operation(operation.operation_id, timeout=10))
```

The SDK requires all explicitly supplied targets, speeds, and accelerations in one action to use the same `Deg(...)` or `Rad(...)` unit. The optional `tolerance` accepts either unit independently and defaults to `Deg(5)`. Use `set_default_tolerance()` and `get_default_tolerance()` to configure the current Python process; see [Set completion tolerance](user/arm.md#set-completion-tolerance). The SDK warns when a nonzero degree value has absolute magnitude below $\frac{\pi}{4}$ or a radian value has absolute magnitude above $4\pi$; `Deg(0)` does not warn. See [arm units and target examples](DEV_SERVER.md#arm-actions-and-waiting). The SDK `target='hardware'` checks the reported transport and capability before motion. `ManagedClient` and `AsyncManagedClient` also accept `ArmAction` and `ArmJog`. Their default sequence policy continues after `commanded_out_of_tolerance`; use `Disallow(COMMANDED_OUT_OF_TOLERANCE)` to stop on that result. Set the SDK wait timeout to cover the movement and feedback check. The observation console displays arm status. Use the command-line interface for arm operations:

```bash
lite3-control --url http://192.168.1.103:8080 --transport real arm action --unit deg --base 0 --shoulder 0 --elbow 0 --wrist 0 --hand 45 \
  --speed 10 --acceleration 10 --execute
lite3-control --url http://192.168.1.103:8080 --transport real arm jog shoulder --unit deg --delta 5 --speed 2 --acceleration 10 --execute
```

These commands move the arm. Check the robot and work area before you run them. Operation polling renews the lease while the CLI waits. Increase `--wait-timeout` for slow movements or longer planned trajectories; its default is 15 seconds. `arm/reconnect` clears the transport latch and remembered targets.

## Operation lifecycle

Hardware target operations return an ID immediately. Before an `ArmAction` writes targets, the server queries fresh feedback. If all requested joints are within `tolerance_deg` and the controller reports `move=0`, the action completes with zero writes. Its `commanded_position_deg` is `null`, and its reason reports that the action was skipped. An initial five-joint action also initializes the saved targets when it is skipped. A later skipped action leaves those saved targets unchanged.

When a target write is needed, the operation enters `moving`. `planned_duration` is measured in seconds when interpolation is used. After the last write, the server queries feedback until a fresh sample reports `move=0`. It checks that sample against `tolerance_deg`. An `ArmAction` checks its explicitly supplied joints; an `ArmJog` checks its selected joint. A result within tolerance is `completed`; a result outside tolerance is `commanded_out_of_tolerance`. The operation includes `observed_moving`, `observed_position_deg`, `commanded_position_deg`, `tolerance_deg`, and `writes`. Observed arm state and cached feedback expose `moving` as a Boolean.

Feedback checks continue while the control lease remains active. Set the client timeout to allow for the requested speed and travel distance. Completion checks target 20 Hz. Use `set_default_completion_frequency(10)` to select 10 Hz in the current Python process, or `--completion-frequency 10` for the CLI. Direct HTTP requests can set `completion_frequency` in hertz. Each query taking more than 2 seconds is stale. Inspect `reason` and `observed_position_deg` for the available evidence. Missing or invalid movement feedback and transport failures produce `fault` and require reconnect. Feedback age starts at the service's query and does not establish when the controller measured the position. Its source and physical stopping still require independent verification, and `stop_verified` remains `false`.

The worker allows up to 2 seconds for a serial reply. Managed-client observations allow 5 seconds for the request. When using `DevClient.arm_state()` or the CLI on a slow connection, set the client timeout to 5 seconds to allow time for the gateway and network transport.

The server stops admitting additional target writes after cancellation, lease expiry or shutdown. A target already admitted to the local or SSH transport can still arrive after the stop request. The service does not have a verified physical stop or hold command for this controller and reports `hold_status: unavailable` once a target has been sent. Use an independent physical stop procedure. A partial write, timeout or failed worker leaves command history uncertain, faults the operation and requires explicit reconnect and fresh five-joint targets. There is no automatic motion retry.

The serial and SSH implementations, action timing, full-joint behavior, cable clearance, physical stopping and gripper response require hardware acceptance. The local tests use synthetic serial feedback and do not establish physical behavior.

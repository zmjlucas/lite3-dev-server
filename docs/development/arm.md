# R5 hardware control

The default `dist` server in `hardware` mode exposes R5 control alongside the dog. The R5 connects by USB serial to the server host, or through the optional `--arm-host` SSH worker. Both devices share the control lease, heartbeat, stop and emergency-stop lifecycle. A dog action ending, a velocity TTL expiring, a stop, a release or a lease expiry revokes that lease and cancels further arm target submissions.

R5 uses full five-joint `T=122` target messages. A `T=105` query returns joint feedback in radians. The serial worker converts the controller's `t` field to the SDK gripper field `hand` and returns all five angles in degrees. The controller's raw shoulder feedback uses the opposite sign convention to shoulder targets. The worker reverses that sign before it uses or returns the feedback. Its magnitude stays unchanged and can differ from the target. Each action or jog requests a fresh T105 sample. Omitted joints use those measured values in the full five-joint T122 command. The gateway adds a jog delta to the observed angle of the selected joint. A partial action or jog can be the first motion after startup, reconnect, or an elasticity change.

The gateway logs the joint and value when a finite feedback angle exceeds a command limit. It keeps the measured value, including in an omitted joint’s target and at the start of an interpolated trajectory. Feedback and command angles can differ for the same physical pose. An omitted joint can move. Check clearance for the whole arm.

Explicit absolute targets and resulting jog targets must be within the inclusive limits: base −180° to 180°, shoulder/elbow/wrist −90° to 90°, and hand −45° to 45°. Speed must be greater than 0°/s and less than 360°/s, or greater than 0 and less than 2π rad/s. Acceleration must be positive and finite. An arm action sends one complete target by default. Its speed and acceleration default to 10°/s and 10°/s². Use an independent physical stop procedure.

A positive base target specifies a counterclockwise angle from zero when viewed from above, as observed in a hardware test. The R5 product manual, section 5.2.2, states clockwise for a positive value and gives no viewing direction. See the [joint diagram](../sdk/assets/images/r5-joints-overview.svg).

Set `interpolation='quintic'` to stream coordinated joint targets with a smooth start and finish. The trajectory begins at the measured pose. The server derives the planned time from the requested speed and acceleration and sends up to 20 target updates per second. The operation reports that time in `planned_duration`. Arm jogs use the same curve. A lease must remain active throughout the operation. Serial timing, firmware tracking, and actual physical motion require hardware verification.

## Adaptive elasticity

With an active control session, `await control.arm.set_adaptive_elasticity(True)` requests the vendor's adaptive setting. Changing holding torque can let the arm drop. Support the arm and check clearance before any change. The SDK can report `commanded_unverified` when the controller provides no readback.

The service times the write separately from preparation. A write acknowledged before the deadline gives `commanded_unverified`. A late acknowledgement gives `timed_out` with `reason_code='action_timeout'` and `writes=1`. The sequence stops in both modes. Check the arm before you send another request. The controller's mode and physical effect remain unverified. A mode change can change holding torque and may cause the arm to move or drop. The controller can move the arm during power-on before the service sends this command. Startup activation and persistence are unknown. Do not use the mode as a verified collision, stall, or thermal protection. The shoulder uses a stepper motor, while the other joints use servos.

Check the arm after a mode change. Joints can move while elasticity is active. A stopped or failed request can leave the command’s effect uncertain. The next action reads the current controller pose.

## Check feedback

Read the cached state with `await robot.arm.status()`. A fresh sample through `await robot.arm.sample()` accesses the serial controller. Opening the port can reset it. Check the [device guide](../sdk/devices.md) for units and full joint names.

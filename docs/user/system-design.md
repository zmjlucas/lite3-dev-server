# System design

## Component map

The Python SDK, command-line tools and browser console connect to the same HTTP service on the perception host. The service sends motion commands to the Lite3 dog and R5 arm. It also receives dog and speaker feedback and captures camera frames.

[![Connections between the client, perception host and robot hardware](assets/images/software-components-and-hardwares.png)](assets/images/software-components-and-hardwares.png)

The perception host connects the HTTP clients to the robot's devices.[^docs/system-design/#component-model] [View full size](assets/images/software-components-and-hardwares.png).

## Request path

For a motion request, follow these components in order.

1. The [SDK](https://github.com/zmjlucas/lite3-dev-server/tree/main/src/lite3/sdk) validates the action. The SDK and service share request definitions in [`lite3.protocol`](https://github.com/zmjlucas/lite3-dev-server/tree/main/src/lite3/protocol).
2. The [HTTP handler](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/http/server.py) checks the route and request body. It passes control requests to [`ControlApplication`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/control/application.py).
3. [`ControlService`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/control/service.py) checks the current lease, sequence number and device state. The device module records progress as it sends commands and receives feedback.
4. The client reads the action or operation record. An HTTP success response can arrive before the first device command, so the managed client waits for the outcome.

Status reads, camera capture and [speaker requests](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#speaker-switch) work without motion ownership. A speaker query sends a request to the dog. A later reply updates the speaker status through the dog feedback receiver.

The [HTTP contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract) lists the routes and fields. Control and camera requests have separate [protocol versions](maintenance.md#build-identification).

## Control lifecycle

The dog and arm share one time-limited control lease. A managed execution normally acquires the lease, renews it during the action or sequence and releases it during cleanup. [Standing hold](dog.md#keep-the-dog-standing) keeps the lease between calls.

[![Control lease acquisition, renewal, release and expiry](assets/images/control-lease-lifecycle.png)](assets/images/control-lease-lifecycle.png)

A lease can end through release or expiry. Both start stop handling.[^docs/system-design/#lease-model] [View full size](assets/images/control-lease-lifecycle.png).

Stop recovery ends when the service reaches `disarmed` or reports an error. A completed action can still lead to `CleanupError` if release fails. Physical stopping requires a separate check on the robot.

A [direct client](sdk-cli.md#check-readiness-with-devclient) checks the response to `acquire()` before it stores the lease. It reads fresh status before each motion request. If a status response shows that the lease expired, the client clears its copy. Further motion requires a new lease.

!!! note "Deployment reservation"
    Control is idle when the lease is free, the dog is disarmed and the arm has no active operation. Before a restart, the running service reserves idle control and blocks new leases. The service manager checks that the same process still holds the reservation and that the reservation is valid. See [Deployment and restart](development.md#deployment-and-restart).

## Action verification

Each managed execution reads the Python process's strict setting once. `DevClient` reads it for each direct motion request. In control protocol 14, the optional `strict` field defaults to `true` and applies to that request, including all actions in a dog batch.

[`verification.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/protocol/verification.py) defines `ReasonCode` and the decision rules. The phase alone can be ambiguous. Two arm operations can both report `failed` with different outcomes.

| Reason | Command history | Decision in relaxed mode |
| --- | --- | --- |
| `COMMAND_CONSTRUCTION_FAILED` | A jog from 89° by +2° exceeds the elbow limit. The service sent no target. | Stop. |
| `TARGET_OUTSIDE_TOLERANCE` | The service sent a 6° hand target. The last reading was 0° with a 5° tolerance. | Warn and permit the next step if control is available. |

The client records each step's original result, then completes the required cleanup before returning or raising. See [SDK verification rules](sdk-cli.md#action-verification) and [sequence results](sdk-cli.md#sequence-results).

## Dog control and feedback

The service sends commands to `192.168.1.120:43893` over UDP. By default, the perception host receives dog feedback on UDP port `43897`. [`state.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/dog/state.py) derives posture and motion readiness. After a confirmed balance loss, only a fresh sample that confirms recovery clears `balance_lost`.

[`posture.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/dog/posture.py) checks the starting posture because one device command switches between standing and lying. For the supported legacy startup state `98`, the receiver reports `awaiting_first_stand`. A fresh, balanced, stationary sample with gait 0 can permit a first stand. If feedback is missing during relaxed movement preparation, the service can skip the switch.

The SDK, CLI and service use the [same action definitions](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/protocol/dog.py) for direction, units and speed limits. A sideways move uses `vy` with `vx` and `yaw` set to zero.

[`transitions.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/dog/transitions.py) clears unused axes before it sends the requested speed. [`actions.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/dog/actions.py) records individual steps in a batch. Consecutive timed movements can run together. The service records `zeroed_at` after the final zero-velocity commands succeed. A failed write stops the sequence in either verification mode.

Before an arm step after a walk, strict mode waits for fresh stationary feedback. Relaxed mode can proceed after successful zero-velocity commands if the new sample is missing. A confirmed loss of balance during movement starts shared stop recovery.

## Arm control and feedback

The [arm gateway](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/arm/gateway.py) uses local serial access or a helper over SSH. The [serial worker](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/arm/worker.py) requests joint angles with `T=105`. It converts the reply to degrees and reverses the raw shoulder sign. For example, `s = -π/4` radians becomes `position_deg.shoulder = 45`.

[`motion.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/arm/motion.py) builds the five-joint `T=122` target from explicit angles and fresh measurements. A jog adds its delta to the measured joint. For a quintic trajectory, the planner uses travel, speed and acceleration to calculate the duration. See [Starting position for arm commands](arm.md#starting-position-for-arm-commands) for the one target form that can proceed after a missing reading.

A `hardware_targets` record stores the goal, the most recent target sent, the write count and the latest measurement. The first fresh reading that reports stationary joints before the deadline determines the result. If the controller keeps reporting movement, the service starts a final query at the deadline. All five angles must be within tolerance. The SDK warns if the final sample still reports movement.

An `adaptive_elasticity` record stores the requested setting and write count. The controller gives no mode readback. Status contains the active or last operation, so only one of `hardware_operation` and `elasticity_operation` can contain a record at a time.

## Camera capture

[`controller.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/camera/controller.py) discovers sources. [`sessions.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/server/camera/sessions.py) associates each capture session with a source and keeps its latest frame. A session can start before the service identifies the camera. The source ID lets clients reuse an active capture.

### Camera HTTP requests

Camera protocol 2 uses `POST /frame/read` for a named read. Set `Content-Type` to `application/json`. Supply exactly one of `kind` or `source_id` and a timeout greater than 0 and at most 60 seconds. For example, this body requests the arm camera.

```json
{"kind": "arm", "timeout": 10}
```

`GET /sources` lists the source IDs. The SDK separates the returned JPEG and any paired depth data into `frame.image` and `frame.depth`. See [Read depth at a pixel](cameras.md#read-depth-at-a-pixel).

The shared selection controls `GET /frame`, `GET /snapshot.jpg`, `GET /stream.mjpg` and the health reported by `GET /healthz`. `POST /source` changes that selection for all shared viewers. The console uses named reads once it has a source ID. It can use `GET /frame` for the configured source during discovery.

[^docs/system-design/#component-model]: The figure includes a rendering from a publicly available model and additional drawings made with ChatGPT.
[^docs/system-design/#lease-model]: The figure includes a rendering from a publicly available model and additional drawings made with ChatGPT.

# System design

## Component map

The client computer runs the Python SDK or command-line tools. The robot host runs the HTTP service. The service connects to dog control, the R5 arm, and the cameras.

[![Software components, robot hardware, and their connections](assets/images/software-components-and-hardwares.png)](assets/images/software-components-and-hardwares.png)

Software components and hardware connections[^docs/system-design/#component-model]. [View full size](assets/images/software-components-and-hardwares.png).

## Request path

The SDK sends an HTTP request to the service. `src/lite3/server/http/server.py` parses the request and sends control operations to `ControlApplication` in `src/lite3/server/control/application.py`. The application coordinates the control and device modules. The response gives the status or an error to the client.

The SDK and service share wire contracts and request validation in `src/lite3/protocol/`. Control and camera requests use separate [protocol headers](maintenance.md#build-identification). The service checks the live control lease, sequence number and device state at dispatch.

Control status includes the server clock, deployment reservation, dog readiness flags and action limits. An operation field can be empty before the first request. Check `dog.crawl_supported` or `arm.capabilities.adaptive_elasticity_supported` for feature support. An arm without a motion gateway can have no capability record.

See the [HTTP contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract) for routes and response fields.

## Control lifecycle

The dog and arm share one time-limited control lease. One managed execution coordinates an action or sequence, including lease acquisition, renewal, results, and cleanup. Lease expiry starts stop handling. After expiry, later control needs a new lease.

[![Control lease lifecycle from acquisition through release or expiry](assets/images/control-lease-lifecycle.png)](assets/images/control-lease-lifecycle.png)

Control lease lifecycle[^docs/system-design/#lease-model]. [View full size](assets/images/control-lease-lifecycle.png).

A stop result describes the software state. Physical stopping remains unverified. A sequence can have completed steps and still raise `CleanupError` during release.

For direct requests, [`DevClient` checks readiness](sdk-cli.md#check-readiness-with-devclient) before acquisition and checks the response before it stores the lease. It reads fresh status before motion. A status response that reports an inactive lease clears the client's local ownership for that session.

!!! note "Deployment reservation"
    Control is idle when the lease is free, the dog is disarmed and the arm has no active operation. Before restart, the running service reserves idle control and returns its process ID and an expiry time. During the reservation, the service blocks new leases. The manager checks that the same process still owns the reservation and that it has time left before restart.

## Action verification

The SDK captures the process default once per managed execution. `DevClient` captures it for each direct motion request. Control protocol `13` accepts a boolean `strict` on motion requests, including a batch of dog actions. An omitted value selects strict mode. A request changes no server-wide default.

The SDK checks a snapshot during preflight. The service checks the live state at dispatch. HTTP acceptance can precede the first device write. The device modules record the delivery evidence and the reason for a stop. `src/lite3/protocol/verification.py` defines `ReasonCode` and the shared decision rules.

The managed client decides whether to continue from the phase, reason and captured mode. For example, an invalid jog and a missed target can both report `failed`. Only the measured miss follows a complete write. The client completes required cleanup before returning or raising. See [Action verification in the SDK](sdk-cli.md#action-verification).

## Dog control and feedback

The control service sends dog commands over UDP. `src/lite3/server/dog/state.py` reads state uploads and remembers confirmed loss of balance until a fresh sample confirms recovery. `posture.py` checks the direction of a posture toggle. Relaxed movement preparation can skip that toggle when the starting posture is unknown.

`transitions.py` controls the device writes and `actions.py` records each step in a batch. Timed movement and direct velocity commands use autonomous mode. Manual mode selection remains available. The stop procedure sends zero commands for both manual and autonomous control.

The service checks feedback during movement. Loss of balance starts the shared stop procedure. The affected step keeps its reason through cleanup. A successful batch records `zeroed_at` after the required zero-velocity writes. See [Dog movement and feedback](dog.md#feedback-during-movement).

## Arm control and feedback

The arm gateway uses a local serial device or a fixed helper over SSH. The serial worker distinguishes a feedback query that received no reply from a transport failure. A relaxed direct action can use all five supplied targets after a missing reading if the connection still accepts writes.

The motion module fills omitted targets from fresh measurements. A jog needs the measured angle to calculate its goal. A quintic trajectory needs a measured start. The gateway resolves the speed before the planner calculates a duration from the travel distance, speed and acceleration limits.

A `hardware_targets` operation records the goal, write count, last target sent and latest feedback. An `adaptive_elasticity` operation records the requested mode and write count. See [R5 command inputs](arm.md#starting-position-for-arm-commands) and [Arm results](arm.md#read-the-result).

## Camera capture

The service discovers supported camera sources and maintains capture sessions. `src/lite3/server/camera/sessions.py` owns session identity, reuse, and lifetime. Each session holds the latest frame for one source. Use a camera kind or source ID for a direct SDK read.

The shared source selection sets the default stream, snapshot and `GET /frame` response. The browser uses `POST /frame/read` for a named camera. It can use `GET /frame` for the configured source before discovery completes. See [Camera HTTP requests](cameras.md#camera-http-requests) and the [camera source guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#switch-camera-sources).

[^docs/system-design/#component-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/system-design/#lease-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.

# System design

## Component map

The client computer runs the Python SDK or command-line tools. The robot host runs the HTTP service. The service connects to dog control, the R5 arm, and the cameras.

[![Software components, robot hardware, and their connections](assets/images/software-components-and-hardwares.png)](assets/images/software-components-and-hardwares.png)

Software components and hardware connections[^docs/system-design/#component-model]. [View full size](assets/images/software-components-and-hardwares.png).

## Request path

The SDK sends an HTTP request to the service. `src/lite3/server/http/server.py` parses the request and sends control operations to `ControlApplication` in `src/lite3/server/control/application.py`. The application coordinates the control and device modules. The response gives the status or an error to the client.

The SDK and service share wire contracts and request validation in `src/lite3/protocol/`. The SDK can check inputs before a request. The service also checks the live control lease, sequence, and device state.

See the [HTTP contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract) for routes and response fields.

## Control lifecycle

The dog and arm share one time-limited control lease. One managed execution coordinates an action or sequence, including lease acquisition, renewal, results, and cleanup. Lease expiry starts stop handling. After expiry, later control needs a new lease.

[![Control lease lifecycle from acquisition through release or expiry](assets/images/control-lease-lifecycle.png)](assets/images/control-lease-lifecycle.png)

Control lease lifecycle[^docs/system-design/#lease-model]. [View full size](assets/images/control-lease-lifecycle.png).

A stop result describes the software state. Physical stopping remains unverified. A sequence can have completed steps and still raise `CleanupError` during release.

## Action verification

The SDK captures the process default once per managed execution. `DevClient` captures it for each direct request. Control protocol `12` accepts a boolean `strict` on motion requests, including a batch of dog actions. An omitted value selects strict mode. A request changes no server-wide default.

The SDK checks a snapshot during preflight. The service checks the live state at dispatch. HTTP acceptance can precede the first device write. The device modules record the delivery evidence and the reason for a stop. `src/lite3/protocol/verification.py` defines `ReasonCode` and the shared decision rules.

The managed client decides whether to continue from the phase, reason and captured mode. For example, an invalid jog and a missed target can both report `failed`. Only the measured miss follows a complete write. The client completes required cleanup before returning or raising. See [Action verification in the SDK](sdk-cli.md#action-verification).

## Dog control and feedback

The control service sends dog commands over UDP. `src/lite3/server/dog/state.py` reads state uploads and remembers confirmed loss of balance until a fresh sample confirms recovery. `posture.py` checks the direction of a posture toggle. Relaxed movement preparation can skip that toggle when the starting posture is unknown.

`transitions.py` controls the device writes and `actions.py` records each step in a batch. The service checks feedback during movement. Loss of balance starts the shared stop procedure. The affected step keeps its reason through cleanup. A successful batch records `zeroed_at` after the required zero-velocity writes. See [Dog movement and feedback](dog.md#feedback-during-movement).

## Arm control and feedback

The arm gateway uses a local serial device or a fixed helper over SSH. The serial worker distinguishes a feedback query that received no reply from a transport failure. A relaxed direct action can use all five supplied targets after a missing reading if the connection still accepts writes.

The motion module fills omitted targets from fresh measurements. A jog needs the measured angle to calculate its goal. A quintic trajectory needs a measured start. Each target operation records the goal, write count, last target sent and latest feedback. See [R5 command inputs](arm.md#starting-position-for-arm-commands) and [Arm results](arm.md#read-the-result).

## Camera capture

The service discovers supported camera sources and maintains capture sessions. `src/lite3/server/camera/sessions.py` owns session identity, reuse, and lifetime. Each session holds the latest frame for one source. Use a camera kind or source ID for a direct SDK read.

The shared source selection changes the default stream and snapshot. The browser console uses direct frame reads for its own camera choice. See [Cameras](cameras.md) and the [camera source guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#switch-camera-sources).

[^docs/system-design/#component-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/system-design/#lease-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.

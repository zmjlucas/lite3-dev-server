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

A stop result gives the software lifecycle state. The result does not show that the robot stops. A sequence can have completed steps and an uncertain cleanup result.

## Dog control and feedback

The control service sends dog commands over UDP. The feedback listener receives state uploads from the configured dog host. Before a posture change or timed action, the service examines the current feedback. It continues to examine feedback during timed actions.

`src/lite3/server/dog/transitions.py` manages posture and mode transitions. `src/lite3/server/dog/actions.py` manages action and sequence state. `src/lite3/server/dog/state.py` reads and classifies feedback. See the [dog action contract](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#predefined-dog-actions) for limits and readiness conditions.

## Arm control and feedback

The arm gateway uses a local serial device or a fixed helper over SSH. The server sends target values and reads controller feedback through that gateway. The motion module checks target and speed values. The SDK exposes five joint names and returns angles in degrees.

Before each action or jog, the gateway requests a fresh five-joint sample. It fills omitted targets from the measured pose and adds a jog delta to the measured angle. The operation records the goal, last target sent, and latest feedback. See [R5 arm control](arm.md).

## Camera capture

The service discovers supported camera sources and maintains capture sessions. `src/lite3/server/camera/sessions.py` owns session identity, reuse, and lifetime. Each session holds the latest frame for one source. Use a camera kind or source ID for a direct SDK read.

The shared source selection changes the default stream and snapshot. The browser console uses direct frame reads for its own camera choice. See [Cameras](cameras.md) and the [camera source guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#switch-camera-sources).

[^docs/system-design/#component-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/system-design/#lease-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.

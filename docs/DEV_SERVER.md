# Lite3 Dev Server

Dev Server centralizes camera streaming, Lite3 UDP commands and R5 serial feedback. Scripts and the browser call one HTTP service; SSH is used for deployment, tunnels and an optional persistent arm helper. No caller can upload arbitrary programs or send arbitrary robot packets through this API.

The observation console is available at `/` and `/control`. The service runs from `~/lite3-dev-server/` as `lite3-dev-server.service`. ROS mode uses the external camera-only `web_video_server`.

The native server prepares the depth, arm and wide-angle cameras in the background. A direct camera read returns the latest available frame and waits for the first frame when a capture is starting. See [camera reads and source selection](CAMERA_STREAM.md#python-camera-sdk).

## Default robot connection

| Setting | Default |
| --- | --- |
| Username | `ysc` |
| Password | `'` (one ASCII single quote) |
| Perception host | `192.168.1.103` |
| Motion control (UDP) | `192.168.1.120:43893` |
| Dog state listener (UDP on the server host) | `43897` |

Use `ysc@192.168.1.103` for SSH. Enter `'` at SSH or sudo password prompts. The observation console is at `http://192.168.1.103:8080/`. All dev server endpoints are available without authentication. The server assumes a secure, trusted network with no public internet access. Do not add authentication to the dev server.

## Environments and control modes

The server and native `view` and `deploy` commands default to `--env dist` with `--control-mode hardware`. That configuration enables hardware commands for both the Lite3 and R5. Use `--env dev` for engineering work. Both environments use hardware transport.

Set `--control-mode readonly` to use camera capture and R5 feedback with motion disabled. Use `--control-mode disabled` to disable the control service. Both environments support these settings.

## Browser observation

The observation console shows camera frames, dog feedback and R5 arm status. Camera selection applies to the page. The page does not acquire a control lease or send motion commands. See the [browser console guide](user/browser-console.md).

## Deploy on the perception host

Use `lite3-deploy` to install the RealSense and ROS2 profile and restart the service. The default source is the package in your active Python environment. This keeps the server on the same version as the client.

```bash
lite3-deploy
```

The development computer needs Python 3.8 or later, `ssh` and `scp`. The perception host needs Python 3.8 or later and Bash. By default, the command connects to `ysc@192.168.1.103` through `ysc@192.168.2.1`. Use `--target` or `--jump` to change these addresses. SSH and sudo can ask for passwords.

| Command | Files sent to the robot |
| --- | --- |
| `lite3-deploy --source local --direct` | Installed package, with a direct SSH connection. Git and internet access are optional. |
| `lite3-deploy --source main:latest` | Latest commit on `main`. |
| `lite3-deploy --source dev:latest` | Latest commit on `dev`. |

To fetch another branch, use `--source BRANCH:latest`, for example `--source feature/field-test:latest`. Supply the full branch name. Branch deployments require Git and repository access. If the fetch fails, the command exits before it connects to the robot.

For every source, the update check compares the installed client version with `VERSION` on `main`. A higher release number produces an `INFO` message. If the check is unavailable, deployment continues silently. The check leaves the installed client and the selected source unchanged.

Before upload, the command checks for idle control. If there is an installation to save, it deletes the old `~/lite3-dev-server-backup-*.tar.gz` archives and creates one backup. The archive includes both server directories, their systemd units and their drop-ins when present. A failed backup stops deployment and can leave no archive. The release directories remain available for manual recovery.

After the upload, the deployer verifies the new build and checks control again. It stops the old systemd service automatically and verifies the running build. For a branch deployment, the installed deployer stops the old service before the branch launcher starts the new build. If the start fails, the service can remain stopped.

Protocols 11 and 12 reserve idle control during the restart. Protocols 1 through 10 only report status. Keep other clients idle until the upgrade finishes. If control is busy or its state is unknown, the launcher leaves the running service in place.

Add `--verbose` to display executed local Git, launcher, SSH and SCP commands as log records on standard error. Each command has a `[command]` marker. Terminal output uses colors when supported; set `NO_COLOR=1` to disable them.

To deploy code from a checkout, install the package from that checkout first. The launcher uploads files from the installed package:

```bash
python -m pip install --upgrade .
lite3-launcher deploy ysc@192.168.1.103 \
  --backend v4l2 --device /dev/v4l/by-id/CONFIRMED_RGB_CAMERA \
  --env dist
```

Use the confirmed camera path in place of the example. Use `--backend none` for a service without camera capture. Deployment writes the current launch options to the service unit. For an existing installation, deploy again and check local systemd overrides for obsolete options. Once ready to replace the current process, use the launcher on the development computer:

```bash
lite3-launcher service status ysc@192.168.1.103
lite3-launcher service restart ysc@192.168.1.103
lite3-launcher service logs ysc@192.168.1.103
```

`lite3-launcher deploy` leaves the current process running until you activate the release. The restart command checks port ownership and idle control. It stops the legacy camera service automatically when that service owns the port. For a detached listener, follow the [service lifecycle guide](CAMERA_STREAM.md#boot-service). Restart verifies systemd and HTTP readiness, including camera-free instances. Add the matching `--remote-port` for custom ports, and use `--expect-build` with the identifier printed by deploy to verify the target code.

From the development computer:

```bash
lite3-launcher view ysc@192.168.1.103 --backend v4l2 \
  --device /dev/v4l/by-id/CONFIRMED_RGB_CAMERA --console
```

Use `--jump ysc@192.168.2.1` if needed, or existing automatic macOS route selection. This opens the console through the local SSH tunnel. Closing this tunnel does not stop the shared server. Lease and command expiry still apply. `view` requires a control-capable listener to report the requested environment, control mode and arm capability. Restart with the requested settings or select a different server port when those settings differ. A reused server keeps its camera configuration. Every native view requires the current camera and development protocol headers. Deploy and restart a listener that lacks either header.

For an already configured service, use `--existing-only` to connect with its current settings:

```bash
lite3-launcher view ysc@192.168.1.103 --existing-only --console

# Keep this command running; use the printed URL from a second terminal or application.
lite3-launcher view ysc@192.168.1.103 --existing-only --url-only \
  --local-port 18081 --remote-port 8080
```

Pass the second command's URL to `DevClient`, for example `DevClient("http://127.0.0.1:18081/")`. The tunnel checks `/healthz` for compatible camera and development protocol headers before printing a URL or opening the console. HTTP 503 is accepted because the control API remains available during camera outages. The check uses the service's existing environment, control and arm settings. Server launch options are rejected in this mode. `--no-open` keeps the readiness check and prints the usual viewer message; `--url-only` prints just the URL to stdout and skips browser opening. Both retain the foreground tunnel until Ctrl+C. See [timeouts and connection failures](CAMERA_STREAM.md#connect-to-an-existing-service).

## Hardware capabilities

For deployment acceptance with **no motion output**, use `--control-mode readonly` with both `deploy` and `view`. This mode provides camera streams, passive dog feedback and R5 feedback reads. It rejects ownership and motion actions without sending dog motion packets, including on shutdown. Check `/api/status` reports `readonly` after explicitly restarting the service. Serial opening can still affect a controller's reset lines, so use the verified DTR/RTS configuration and an unoccupied device. The service needs access to the serial device group (on Ubuntu, a service-only `SupplementaryGroups=dialout` drop-in can provide it without changing the login account).

Dog and R5 hardware output are available together with the default `hardware` control mode in `dist` and `dev`. The default motion target is `192.168.1.120:43893`. Use `--dog-host 192.168.1.120` to set the same host explicitly. The default serial device is `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`. Use `--arm-device` to select a confirmed serial node. The service account needs serial permissions and pySerial and runs without interactive sudo.

Timed dog actions additionally require measured state uploads. The service owns a passive UDP listener on `--dog-state-port 43897` and accepts state packets only from the configured `--dog-host`. Configure the robot's upload destination to the server host and this UDP port, with the matching route and firewall access. Changing the listener port also requires changing the robot's upload destination. The listener sends no subscription or configuration commands to the robot.

Use `lite3-launcher doctor ysc@192.168.1.103` for a [read-only deployment report](CAMERA_STREAM.md). It distinguishes UDP bind conflicts, missing feedback and stale feedback, and reports bundle versions, RGB ownership and serial permissions. Its `OPTIONS /api/diagnostics` snapshot reads cached control/camera state without expiring a lease or opening serial. Legacy servers reject OPTIONS without reading control status. The snapshot includes schema version `1` and startup process identity/configuration; it remains available with the camera disabled or unhealthy. Current servers also expose the snapshot through `GET /api/diagnostics`.

For coexistence with an existing ROS receiver on UDP 43897, add `--dog-state-interface eth0` to deployment (use the actual interface receiving motion-host uploads). This selects Linux `AF_PACKET` capture of incoming unicast packet copies. ROS keeps its UDP listener and receives the original packets. The dev-server's receiver sends no packets and changes no ROS, routing or firewall settings. The source IP and destination port still come from `--dog-host` and `--dog-state-port`.

```sh
lite3-launcher deploy ysc@192.168.1.103 --backend realsense \
  --wide-angle-host 192.168.1.120 --dog-state-interface eth0
lite3-launcher service restart ysc@192.168.1.103
```

The installer grants `CAP_NET_RAW` when capture is selected for real hardware dog control, bounds the service capabilities to that capability, and keeps it running as the deployment user. Manual launches need equivalent permission. A kernel socket filter selects the robot's state uploads; the receiver checks the interface's local IPv4 destinations, IPv4/UDP lengths and checksums, and rejects fragmented traffic. Its existing 0.5-second freshness limit includes capture-queue delays. Missing permission or stopped uploads leave timed actions unavailable with a reason in `dog.feedback.reason`. Transient interface failures retry once per second and refresh local addresses on reopen; restart the service after changing interface addresses while capture is running. `/api/diagnostics` reports the selected interface in `runtime.config.dog_state_interface`.

With the interface option omitted, the default exclusive UDP listener requires a free port. An occupied port leaves posture changes and predefined actions unavailable; camera and HTTP service continue operating. Posture requests require fresh measured state. Stop remains available without posture feedback.

The decoder accepts two exact `0x0901` layouts: the legacy 200-byte `RobotState` in a 212-byte upload, and the modern 208-byte structure in a 220-byte upload. The legacy layout uses four-byte packing and has no policy field; its offsets are covered by a real sz0udr capture. The modern layout follows the pinned upstream [Lite3_ROS protocol.hpp](https://github.com/DeepRoboticsLab/Lite3_ROS/blob/e4ab5dc1c7f3ff46274162a1ef302253936578aa/src/transfer/include/protocol.hpp#L29-L55). Header size and actual length must agree. Both layouts require fresh, balanced standing feedback before enabling a timed action. Flat gait states 0, 4 and 5 are recognized; each operation checks its required gait.

The legacy startup report `basic_state=98` exposes `initialization="awaiting_first_stand"`, with `posture="unknown"` and `motion_ready=false`. On the inspected Deeprcs 2.0.153 firmware, this value masks posture while `first_back_zero_flag` is clear; the stand command handler sets that flag before physical completion. A fresh, balanced, stationary legacy report with gait 0 can therefore authorize one standing request. Both lying requests still require a known posture. The writer rechecks the same source immediately before dispatch and waits for newer stationary standing feedback before enabling movement. Native 208-byte state 98 remains unsupported. Wire layout recognition does not identify firmware version; the cold-start transition still requires hardware acceptance testing on each deployed firmware.

Rejections include the posture stage, raw state values, feedback age and initialization state. Connection failures produce a separate logged diagnosis with SSH tunnel guidance. HTTP posture conflicts retain the server diagnosis.

R5 is attached by USB to the perception host. Normally the server owns serial locally, avoiding per-command SSH. If the server runs on another Linux host and needs remote serial access to the perception host, configure `--arm-host ysc@192.168.1.103` with verified OpenSSH configuration/known hosts and noninteractive authentication. One fixed persistent helper handles serialized queries and target writes. Opening serial occurs on the first arm read or action; no background scan or automatic reconnect opens it. A failed session requires explicit `arm/reconnect` before another read or action. DTR/RTS are cleared before opening; opening may still reset a controller, so confirm its behavior on the device. Exclusive serial locking does not prevent unrelated software that ignores locks.

Hardware R5 motion uses the same shared control lease as the dog in normal `hardware` mode. Five-axis targets and jogs use local serial or the configured SSH host. Before each action or jog, the service reads all five joint angles from the controller. Omitted targets keep their measured values. [R5 hardware control](R5_DIAGNOSTICS.md)

The R5 helper sends `{"T":105}` and validates `T=1051` replies. The controller's raw shoulder feedback uses the opposite sign convention to shoulder targets. The helper converts the feedback from radians to degrees and reverses the shoulder sign before use. The magnitude stays unchanged. SDK `position_deg` records expose `base`, `shoulder`, `elbow`, `wrist` and `hand`. Cached feedback and operation `observed_position_deg` use the same converted values.

A positive base target specifies a counterclockwise angle from zero when viewed from above, as observed in a hardware test. The R5 product manual, section 5.2.2, states that a positive value turns clockwise and gives no viewing direction. See [R5 joint names](user/arm.md#joint-names).

## Speaker switch

The speaker switch sends the vendor's `0x2101030D` command to the configured motion host. It supports on, off, and a state query. These operations require hardware control mode but do not take the motion lease. The server keeps speaker-send errors separate from dog and arm motion. A successful send confirms only that the local UDP socket accepted the datagram.

```python
from lite3.sdk import DevClient

robot = DevClient('http://192.168.1.103:8080')
robot.set_speaker(True)
robot.query_speaker()
status = robot.speaker_status()
print(status.enabled, status.age_s)
```

The query returns after the datagram is sent. Read `speaker_status()` later for the latest valid `0x11050F08` reply. `enabled` and `age_s` are `None` until a reply is observed. A successful switch or query send clears the previous observation. The reported age includes time that a reply may have spent in the receive queue. Replies use the existing dog feedback receiver, including passive capture when configured. The robot's feedback destination must reach that receiver. The protocol has no query identifier, so a received state is an observation and cannot prove that a particular request changed the switch. The switch and response format require hardware validation on this robot. This interface does not send audio files or synthesize speech.

## Control lifecycle and limits

1. Acquire the sole control lease. It expires after two seconds without heartbeat.
2. Explicitly prepare the dog using `dog/stand-up` from a confirmed lying posture, or `dog/stand-up-if-not` to accept an already standing dog. A needed posture change sends `(0x21010202, 0, 0)` once, waits for fresh target feedback received after dispatch, then configures movement mode, low-speed gait, manual mode and autonomous mode. The manual-mode command clears voice mode before autonomous velocity is enabled. Continue renewing the lease while preparing. `dog.phase == "ready"` includes observed standing and completion of the mode sequence. The entire posture operation has a 10-second server deadline.
3. Start one predefined action, or send bounded velocities with increasing sequence numbers and a short TTL (at most 0.5 seconds). Renewing a lease leaves both the action duration and velocity TTL unchanged.
4. Stop/release, expired lease or command, communication failure and service shutdown cancel pending motion and stand stages. A stop revokes the lease, so subsequent movement requires reacquiring and preparing again.
5. Software emergency stop latches and rejects motion. Explicit reset with the currently observed `safety_revision` clears the latch; it does not reacquire control or resume movement.

| Field | Server limit | Meaning |
| --- | --- | --- |
| `vx` | ±1.0 m/s | Native forward velocity |
| `vy` | ±0.1 m/s | Native lateral velocity |
| `yaw` | ±0.3 rad/s | Native yaw rate |
| `ttl` | >0, ≤0.5 s | Command lifetime using server monotonic time |
| Translation `speed` | 0–1 m/s | Requested speed magnitude; default 0.1 m/s |
| Action turn `speed` | 0–0.3 rad/s | Positive speed for left/right turns |
| Action `duration` | >0, ≤10 s | Monotonic lifetime from the first movement output |
| Arm joints | finite values | Absolute targets or relative jogs on `base`, `shoulder`, `elbow`, `wrist`, `hand` |
| Arm `speed` | >0 and <360°/s | Requested action or jog speed |

Limits reject out-of-range inputs, boolean values, NaN/infinity, unknown fields/actions, stale sequences and wrong/expired leases. Raw lateral/yaw values retain the native sign convention. Timed `forward` and `backward` use signed autonomous `vx` commands. The other two axes are zero during translation. Turns use autonomous velocity: `turn_left` maps to negative native `yaw`, and `turn_right` maps to positive native `yaw`. The yaw mapping follows the sign conversion in the pinned upstream [Lite3_ROS Jetson2Motion.cpp](https://github.com/DeepRoboticsLab/Lite3_ROS/blob/e4ab5dc1c7f3ff46274162a1ef302253936578aa/src/transfer/src/Jetson2Motion.cpp#L383-L386).

### Predefined dog actions

Set `speed` on each `DogAction` or translation request. The value is a magnitude from 0 to 1 m/s, inclusive. `forward` sends a positive `vx` command and `backward` sends a negative one. An omitted translation speed defaults to 0.1 m/s. Zero holds zero velocity for the action duration. The manufacturer specifies an autonomous `vx` command range of −1 to 1 m/s. Actual speed, stopping distance, and firmware behavior require hardware validation.

All timed movement uses low gait and autonomous mode. After an explicit switch to manual mode, the writer zeros both command families, selects movement mode and low gait, sends the autonomous-mode command, and waits for a fresh stationary sample newer than the gait command. Standing preparation retains its manual-mode command to clear voice control. Actual speed, backward behavior and stopping distance require hardware acceptance.

`dog.capabilities.actions` publishes each supported action’s native `axis`, `sign`, `max_speed` and `speed_unit`; `dog.capabilities.max_duration` publishes the duration bound in seconds. `dog.capabilities.max_sequence_actions` gives the maximum number of actions accepted in one continuous batch. `dog.limits` describes the autonomous velocity bounds. Capability metadata describes supported parameters, while `actions_enabled` describes current readiness.

While an action runs, the server continues checking fresh suitable feedback and accepts `motion_state` 0 or 1. Missing, stale or unsuitable feedback stops the action. `dog.raw_velocity_ready` indicates whether fresh suitable feedback and the current autonomous mode permit a new raw velocity request. The duration begins with the first movement output. A zero-speed action starts its duration after the zero-velocity writes. Timed actions use a 20 Hz autonomous writer. A second action or raw velocity request cannot replace an active action. Keep sending lease heartbeats until the action ends; lease expiry takes precedence over the requested duration. The low-level `DevClient` and programmatic browser client require explicit acquisition, preparation and heartbeats. Both managed clients handle those steps automatically.

`dog.action` is null before the first action. Thereafter it contains `id`, `name`, `speed`, `duration`, `phase`, `reason` and `remaining_s`. Translation speed is in m/s; turn speed is in rad/s. The phase is `running`, `completed`, `timed_out`, `cancelled`, or `fault`. A standalone `dog/action` completion runs the bounded stop sequence and revokes ownership. Inspect the terminal phase and reason before proceeding. Reported completion describes the server’s timed command lifecycle; physical stopping remains unverified.

`dog/action/sequence` accepts 1–128 consecutive dog actions and validates the whole batch before starting. The first action requires fresh standing feedback. At each transition the writer checks fresh motion-ready feedback, accepts standing or walking, clears axes no longer in use, and changes output without a client round trip. Translations and turns use the same autonomous mode. Each queued entry starts its preparation timeout when it becomes active. Drive-mode preparation after an explicit manual switch also has a three-second limit. Action duration starts after its first movement output, or after zero-velocity writes for a zero-speed action. `dog.sequence` reports the batch ID, phase and ordered action records; an action awaiting its turn has phase `queued`. On successful completion, the writer sends zero velocity, records its server-monotonic `zeroed_at` time, returns the dog to `ready` and retains the lease. The caller must keep the lease alive while needed and release it when finished. Failure, lease expiry, cancellation and estop stop further actions. Each active or completed action also has an ordinary action ID for lookup.

A timeout stops the batch and revokes control. The server sends its stop commands before another action. On loss of connectivity the lease can also expire. Physical stopping remains unverified.

Each entry accepts positive, finite `timeout` and `preparation_timeout` values in seconds, each with a default of 30. The server starts the action timeout with the first movement or zero-velocity output. If the requested duration has elapsed by the deadline, the action completes. Otherwise the server records `timed_out` with the stage reason. A managed sequence can continue after stop recovery under a new lease. For consecutive successful batches, a continuation submitted within two seconds may identify the preceding completed batch with `continue_from` while feedback still reports walking. Intervening arm, posture, mode-switch or velocity commands invalidate that continuation.

Keep the returned action `id` to query it through `POST /api/dog/action/status` after another action starts or control changes hands. The lookup returns the active action or a retained terminal snapshot with the original ID, parameters, phase and reason. The process retains at most 128 terminal records for 300 seconds from each terminal transition, evicting the oldest completions first. Reads leave that retention deadline unchanged. Running actions remain queryable independently of these limits. Unknown, evicted or expired IDs return HTTP 404 with `code: "not_found"`; restarting the process clears history. The global `dog.action` summary continues to show the current or most recent action, including its terminal state after lookup retention expires.

An action lookup requires only the ID and leaves leases, control sequences, action timing and motion unchanged. The writer remains responsible for advancing deadlines and stopping motion. A lookup can briefly report `running` with `remaining_s=0` while the writer processes a due deadline.

Dog sends use the stock little-endian `<III` and `<IIId` formats. An independent worker maintains heartbeat and autonomous movement output at 20 Hz. Every hardware dog stop path, including release, expiry and shutdown, repeats ten bounded bursts. Each burst first attempts the vendor’s voice cancellation (`0x21010C0A`, value `0`) to clear legacy voice actions from other controllers, then heartbeat, zeros for all three manual joystick axes and all three autonomous velocity components, and stationary packets. Each packet is attempted independently, including when cancellation fails. Posture changes always use `0x21010202`; this service never starts a voice action. Stop and cancellation never send a posture toggle. There is no UDP acknowledgement; a successful send does not prove execution or physical stop. The separate soft-estop and torque-release opcodes remain unused.

Software emergency stop latches motion and requests cancellation. Dog hardware mode attempts the bounded zero-velocity and stationary burst. R5 cancellation prevents new target submissions; a target already in transit may still reach the controller. The service cannot verify that the arm has stopped. OS stalls, process termination, power loss or controller failure can defeat software stopping. Retain the physical stop procedure and clear operating space. Command TTL is a server deadline. Physical stopping remains unverified.

## Posture functions

`DevClient` and the browser client expose these methods. Managed clients use the corresponding `DogPosture` action with `run`:

| Method | Required starting posture | Already at target |
| --- | --- | --- |
| `stand_up()` | Lying down | Error directing the caller to `stand_up_if_not()` |
| `stand_up_if_not()` | Lying or standing | Preserve posture and finish any required movement preparation |
| `lie_down()` | Standing still | Error directing the caller to `lie_down_if_not()` |
| `lie_down_if_not()` | Lying or standing | Succeed without a toggle |

The managed action names are `standUp`, `standUpIfNot`, `lieDown`, and `lieDownIfNot`, respectively.

The server checks fresh feedback when accepting the request and again immediately before the toggle. `dog.feedback.posture` is `lying`, `standing` or `unknown`. Lying requires basic state `1`; standing requires basic state `6`. Both require stationary, balanced feedback no older than 0.5 seconds. Standing posture classification is independent of gait; timed actions and raw velocity use low-speed gait. Missing, stale, moving, transitional or unrecognized feedback rejects posture operations, including conditional calls. The verified legacy cold-start state `98` is an initialization source that can authorize standing only, under the guards described above; its posture stays `unknown`. Native 208-byte state `98` remains rejected. Lease and posture deadlines are checked again under the feedback lock at the toggle write. Standing preparation also requires a standing sample newer than its low-gait command.

Posture requests return status immediately. `dog.posture_action` contains `id`, `name`, `phase` (`running`, `completed`, `cancelled`, `fault`) and `reason`. Direct clients must maintain their lease and poll this operation. The server requires a newer `sample_monotonic` than the send time to confirm an actual transition. A timeout or uncertain send ends the operation without replaying the toggle. A completed lying operation leaves the direct caller's lease active. Stop and release preserve physical posture; `dog.phase='disarmed'` describes control ownership/readiness.

Strict direct calls raise `DevClientError` on HTTP 409, or `PreflightError` when a configured target detects the conflict before POST. Managed calls follow the existing `ActionResult` convention: rejection produces `phase='fault'` with a conditional-operation hint in `reason`. Acquisition uses the preparation timeout. Each posture action starts its own timeout on execution. Cleanup has a separate budget. Async calls support task cancellation. The existing direct `stand()` method and `/api/dog/stand` have strict semantics and reject an already standing dog. Upgrade the server before using these clients. Use `DogPosture('standUpIfNot')` for managed conditional preparation.

The default [startup hook](user/startup-hook.md) prints dog status, arm status, and camera sources before the example runs.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogPosture

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080') as robot:
        result = await robot.run(DogPosture('standUpIfNot', timeout=15))
        if result.phase != 'completed':
            raise RuntimeError(result.reason)
        result = await robot.run(DogPosture('lieDown', timeout=15))

asyncio.run(main())
```

For sequences, use `DogPosture('standUp')`, `DogPosture('standUpIfNot')`, `DogPosture('lieDown')` or `DogPosture('lieDownIfNot')` alongside `DogAction` and `ArmJog`. Multi-step managed sequences retain one lease. At a boundary from a dog action to an arm or posture step, the client waits for zero-velocity writes and fresh stationary feedback sampled afterward. A later dog action prepares again if the posture step left the dog unprepared.

## HTTP contract

All camera and control endpoints use anonymous trusted-LAN access. `GET /api/status` is public and returns `environment`, `mode`, latch, lease occupancy, dog phase, limits and arm capability. The lease ID is omitted. Pass the opaque `safety_revision` observed by the operator to reset. Every emergency stop, newly latched transport fault and successful reset changes it, so a delayed reset cannot clear a newer latch. Every control POST requires `Content-Type: application/json`, one bounded Content-Length and an object body. The body limit is 4096 bytes, or 16384 bytes for `dog/action/sequence`. Browser requests with an Origin must match the server origin.

`dog.stop_revision` identifies the latest stop attempt and changes when a new stop begins. Its initial value is `null`.

Arm status includes `connected`, `reconnect_required`, `hardware_capabilities`, `hardware_operation` and `cached_feedback`. The Python SDK also exposes the hardware capability and operation under `arm.capabilities` and `arm.operation`. The cache is `null` until a sample exists; samples include source, query time, age and freshness. Use `arm_state()` for a live sample. Hardware feedback and commanded targets are reported separately. See [R5 hardware control](R5_DIAGNOSTICS.md).

| POST path | JSON body |
| --- | --- |
| `/api/speaker/set` | `{"enabled":true}` or `{"enabled":false}`; returns `{"sent":true}` |
| `/api/speaker/query` | `{}`; requests a speaker state upload and returns `{"sent":true}` |
| `/api/control/acquire` | `{"owner":"my-script"}`; response includes the private `lease` |
| `/api/control/heartbeat` | `{"lease":"..."}` |
| `/api/control/release` | `{"lease":"..."}` |
| `/api/control/estop` | `{}`; any LAN client can stop |
| `/api/control/reset` | `{"revision":"<observed safety_revision>"}`; stale revisions are rejected |
| `/api/dog/stand-up` | `{"lease":"...","seq":1}`; strict stand-up |
| `/api/dog/stand-up-if-not` | `{"lease":"...","seq":1}`; accept an already standing posture |
| `/api/dog/lie-down` | `{"lease":"...","seq":2}`; strict lie-down |
| `/api/dog/lie-down-if-not` | `{"lease":"...","seq":2}`; accept an already lying posture |
| `/api/dog/stand` | `{"lease":"...","seq":1}`; compatibility alias for strict stand-up |
| `/api/dog/velocity` | `{"lease":"...","seq":2,"vx":0.1,"vy":0,"yaw":0,"ttl":0.3}` |
| `/api/dog/set-autonomous` | `{"lease":"...","seq":2,"enabled":true}`; returns `dog.autonomous_action`, which tracks writer dispatch |
| `/api/dog/action` | `{"lease":"...","seq":3,"name":"forward","speed":0.5,"duration":1,"timeout":3,"preparation_timeout":10}`. Both timeouts are optional. |
| `/api/dog/action/sequence` | `{"lease":"...","seq":4,"actions":[{"name":"forward","duration":1,"timeout":3},{"name":"turn_left","duration":0.5,"preparation_timeout":10}]}`. The response includes `dog.sequence`. |
| `/api/dog/action/status` | `{"id":"<action_id>"}`; ID must be a string of 1–128 characters; returns `DogActionStatus` without a lease or sequence |
| `/api/dog/stop` | `{}` for an observer stop, or current `lease`; a stale supplied lease is rejected |
| `/api/arm/jog` | `{"lease":"...","seq":3,"joint":"e","delta":1,"speed":2,"tolerance":5,"completion_frequency":20,"timeout":8}`. Delta is relative to the measured angle. Completion frequency defaults to 20 Hz and timeout to 30 seconds. |
| `/api/arm/action` | `{"lease":"...","seq":4,"targets":{"b":10},"speed":10,"acceleration":10,"tolerance":5,"completion_frequency":20,"timeout":8}`. Specify one or more absolute targets in degrees. Speed, acceleration, tolerance, completion frequency, timeout and interpolation are optional. Set `"interpolation":"quintic"` for a smooth trajectory from the measured pose. |
| `/api/arm/state` | `{}`; explicit hardware serial query |
| `/api/arm/observe` | `{}`; request one observation when the arm is idle. Returns `observed` and `busy`; the sample is available in cached feedback. |
| `/api/arm/reconnect` | `{}` clears a failed session. The next read or action opens the transport. |
| `/api/arm/operation` | `{"id":"<operation_id>"}`; read the current/latest matching hardware operation without a lease. Unknown or superseded IDs return 404. |
| `/api/arm/stop` | `{}` for an observer stop, or `{"lease":"..."}` for the current owner. Requests cancellation, revokes the shared lease and returns control status. |

`GET /api/speaker/status` returns `{"enabled":null,"age_s":null}` until a speaker reply is observed. An observed reply contains a boolean and its age in seconds.

Success is HTTP 200; validation 400, origin 403, missing action 404, ownership conflicts 409, too-large body 413, safety latch/capability block 423, transport/unavailable 503. Error bodies contain `error`. The Python SDK retries control reads after transport failures, including reads that use POST. Commands are sent once. A transport failure can mean an operation was accepted but the response was lost; reacquire only after inspecting status and taking appropriate stop action.

Control-service errors also carry an optional stable `code`: `invalid_request`, `not_found`, `conflict`, `locked` or `unavailable`. The HTTP adapter maps these to 400, 404, 409, 423 and 503. Other errors can contain only the `error` string. SDK callers can inspect `DevClientError.status`, `DevClientError.code` and the error message. A code is retained only when the protocol header and complete error envelope validate; missing, empty or untrusted codes yield `None`. Existing HTTP status and message fallback behavior is preserved.

### Protocol contract

Responses must advertise exactly one `X-Lite3-Dev-Protocol: 10` header. The SDK and browser reject a missing or incompatible version. Protocol 10 gives each dog or arm action its own timeout. It uses fresh arm feedback to construct targets and decide completion. Upgrade the SDK, service, browser assets and deployment tools together.

SDK 0.9.0 used control protocol 5. Update the SDK, server, browser assets and deployment tools together. Replace `SetSpeed` and `set_speed` calls with a numeric `speed` on each forward or backward action. The old `SpeedLevel`, speed-level status and capability fields, and `get_speed` observation are removed. Raw `vx` now accepts −1 to 1 m/s. The camera protocol remains version 1.

Change imports from `lite3_dev_server` to `lite3.sdk` and update the mypy plugin path to `lite3.sdk.mypy_plugin`. The `BaseAngle`, `JointAngle`, `HandAngle`, `ArmSpeed`, and `ArmSpeedDegrees` aliases are removed; range metadata remains on the relevant parameters. Arm speed commands now require values greater than 0 and less than 360°/s.

Development builds with SDK 0.8.0 used protocol 4 and three translation speed levels. Review action durations and expected travel when migrating to numeric speeds.

SDK 0.6.0 used protocol 3, explicit `Deg(...)` or `Rad(...)` motion values, and a matching updated server.

The current arm tolerance defaults to `Deg(5)` and can use a different angle wrapper from the motion values. Use `set_default_tolerance()` and `get_default_tolerance()` to change or read the SDK default in the current Python process. HTTP bodies use numeric degrees. See [Set completion tolerance](user/arm.md#set-completion-tolerance).

The Python SDK validates required response fields, nested objects, discriminators and finite numeric values before returning dataclasses. Additional fields require an updated SDK data model. Unknown values of existing enums and missing or incorrectly typed required fields raise `DevClientError`; these changes require an updated contract. Action-ID lookups and speaker requests preserve ownership on validation failure. Validation failures from other requests clear ownership for the originating session, while a newer session remains intact. Keep wire-incompatible changes behind a new protocol version and update the SDK, browser client and contract tests together.

The passive arm fields remain optional in protocol 3. The SDK validates them when present and exports `ArmCommissioning`,
`ArmCachedFeedback` and `ArmObservationStatus`; new hardware operations also expose `ArmHardwareOperation`. Optional attributes are `None` when earlier servers omit them.

`GET /api/status` returns a full `ControlStatus`, including when its mode is `disabled`. Control, dog and arm fields are required. An SDK release version is independent of the HTTP protocol version.

SDK 0.7.0 and its tools use hardware endpoints. Existing scripts that pass `--dry-run` must remove that option. Deployment and service commands connect to the target and run their operation. Review each command before you run it.

## Control CLI

Installing the SDK with `python -m pip install .` provides `lite3-control`. You can also run `python -m lite3.sdk`. Both use Python 3.8+; Python 3.8 additionally installs `typing_extensions` for range annotations. `lite3-launcher` provides deployment and SSH tunnels.

```bash
lite3-control --help
lite3-control --url http://192.168.1.103:8080
lite3-control --url http://192.168.1.103:8080 status
```

The default command reads `/api/status`. It acquires no lease and opens no R5 serial session. The default URL is `http://127.0.0.1:8080`. For a direct robot connection, pass `--url http://192.168.1.103:8080`. Common options can appear before or after the subcommand. To check a target explicitly, add `--transport real`; a mismatch fails before acquisition or control requests.

Connect to the robot service, then run a timed action:

```bash
lite3-control --url http://192.168.1.103:8080 --transport real dog forward --speed 0.5 --duration 1 --execute
lite3-control --url http://192.168.1.103:8080 --transport real dog turn_left --speed 0.2 --duration 1 --execute
```

Use `--speed` with `forward` or `backward` to select a speed from 0 to 1 m/s. The default is 0.1 m/s. For `turn_left` and `turn_right`, `--speed` is 0 to 0.3 rad/s and defaults to 0.2 rad/s. Supply `--duration` for each action. An executed timed action acquires one lease, starts stand preparation, waits for fresh standing readiness, submits one action and waits for its terminal result. Lease heartbeats continue through preparation and execution. Cancellation and faults return failure.

Motion and reset require both an explicit transport and the full `--execute` flag. Abbreviations such as `--exec` are rejected. Check the robot and work area before you run a motion command.

Use the R5 commands to read feedback, set absolute targets, or jog from the observed pose.

```bash
lite3-control --url http://192.168.1.103:8080 --transport real arm state
lite3-control --url http://192.168.1.103:8080 --transport real arm action --unit deg --base 0 --shoulder 0 --elbow 0 --wrist 0 --hand 45 --execute
lite3-control --url http://192.168.1.103:8080 --transport real arm jog elbow --unit deg --delta 1 --speed 2 --execute
lite3-control --url http://192.168.1.103:8080 --transport real arm operation OPERATION_ID
```

`arm state` explicitly requests serial feedback. Motion requires `--execute` and an explicit transport. The CLI polls acknowledged operations while renewing the lease and accepts `--tolerance` in the selected angle unit. When omitted, the CLI uses 5° with either `--unit deg` or `--unit rad`. Completion checks all five joints. At the action deadline a fresh sample can meet tolerance even when the controller still reports motion. Verify the physical arm independently. [R5 hardware control](R5_DIAGNOSTICS.md)

For recovery after a failed session, run `lite3-control --url http://192.168.1.103:8080 --transport real arm reconnect`. The next read or action opens the transport.

`dog stop`, `arm stop` and `estop` are explicit observer operations and need no lease or `--execute`. Reset requires a revision obtained from status:

```bash
lite3-control --url http://192.168.1.103:8080 dog stop
lite3-control --url http://192.168.1.103:8080 arm stop
lite3-control --url http://192.168.1.103:8080 estop
lite3-control --url http://192.168.1.103:8080 --transport real reset --revision OBSERVED_SAFETY_REVISION --execute
```

Every command except help writes one JSON object to stdout. Success has `ok: true`, `command` and `result`; failures have `ok: false`, `command`, `kind` and `error`. A rejected HTTP request can also include `http_status`. Terminal motion failures include the returned state in `result`. Status and dog actions return `ControlStatus`; arm jogs return the terminal `ArmOperation`. The jog result is the operation snapshot; SDK cleanup then releases any remaining lease. Explicit arm queries return the corresponding SDK response. Private lease IDs are omitted. Diagnostics use stderr.

| Exit code | Meaning |
| --- | --- |
| `0` | Successful query or accepted terminal motion result |
| `2` | Invalid arguments, missing full execution flag, or missing motion transport |
| `1` | Transport mismatch, service rejection, failed/cancelled operation, timeout, or cleanup failure |
| `128 + signal` | Interrupted: SIGINT `130`, SIGTERM `143`, SIGHUP `129` where supported |

SIGINT (Ctrl+C), SIGTERM and supported SIGHUP handlers prevent subsequent commands and enter SDK lease cleanup. An in-flight SDK call returns before cleanup, allowing a successful acquisition to record its lease. Repeated signals leave cleanup running. The CLI restores the previous handlers on exit. Cleanup uses the SDK's lease-scoped release; communication errors can leave server lease expiry responsible for cancellation. JSON includes `cleanup_error` when release fails. Physical stopping retains the service's existing limitations.

`--timeout` limits each HTTP request (default 2 seconds, maximum 10). For arm actions and jogs, `--action-timeout` sets the server deadline in seconds after its first fresh feedback read (default 30). By default the CLI waits for the hardware arm result through preparation and the final read. Supply `--wait-timeout` to set an explicit client wait limit. A shorter wait can expire before the result and trigger lease cleanup. Dog command waits default to 15 seconds. Use positive, finite values. DNS lookup follows operating-system timeouts.

`--completion-frequency HZ` sets the target frequency for completion checks, initially 20 Hz. For arm actions it also selects the server's `T=105` query frequency. Lease heartbeats use their own schedule.

## Release and build identity

`VERSION` declares SDK release `0.11.0`. This checkout requires control HTTP protocol `10`. Each release increases the three-part version; compatible releases may share a protocol version.

Built wheels and source distributions contain `_build.json`. It records the release, full source commit, whether the checkout had local changes, and a deterministic SHA-256 build identifier derived from the artifact's source bytes and provenance. Rebuilding a wheel from an unchanged source distribution preserves this information. Changes to its code or `VERSION` produce a new identity with unknown source provenance. Git is needed at build time to establish a source commit; installed wheels and deployed servers can read their metadata without Git.

Install a newer release with a normal upgrade, from its checkout or wheel:

```bash
python -m pip install --upgrade .
# Or install the wheel built from the desired release:
python -m pip install --upgrade dist/lite3_dev_server-0.11.0-py3-none-any.whl
python -c "import lite3.sdk as sdk; print(sdk.__version__); print(sdk.BUILD_INFO)"
python -m pip show lite3-dev-server
```

`BUILD_INFO` is an immutable `BuildInfo` tuple with `version`, `source_commit`, `source_dirty`, and `build_id`. Source fields are `None` when provenance is unavailable. A checkout with changes records its base commit and `source_dirty=True`. The content identifier also distinguishes changes within that checkout. SDK and server bundles contain different files and have their own build identifiers.

Every service response produced by the application, including `/api/status`, `/healthz` and application errors, includes:

| Header | Meaning |
| --- | --- |
| `X-Lite3-Release` | Release version |
| `X-Lite3-Build` | `sha256:` followed by the build digest |
| `X-Lite3-Source-Commit` | Full source commit, or `unknown` |
| `X-Lite3-Source-Dirty` | `true`, `false`, or `unknown` |

Read the active listener through the local tunnel:

```bash
curl -sS -D - -o /dev/null http://127.0.0.1:18080/api/status
```

The launcher captures the deployment files and their manifest before connecting over SSH. The server verifies the deployed code and web assets against the manifest and fixes its identity at startup. An incomplete upload or later file modification causes a fresh process to report unknown identity. After deploying updated files, the existing process keeps reporting its original identity. An explicit restart loads the new build; for an installed systemd service, use `lite3-launcher service restart ysc@192.168.1.103 --expect-build sha256:YOUR_DEPLOYED_DIGEST`, then repeat the HTTP check. See [shared server lifecycle](CAMERA_STREAM.md#shared-server-lifecycle) for detached servers.

A source checkout can determine its identity using `VERSION`, Git and the source files at startup. Copies without Git report unknown source fields. Standalone files without a valid build manifest report `unknown` for all four headers. A source run and a deployment can contain different file sets and therefore have different content identifiers.

To prepare a release, update `VERSION` to a value greater than the previous release, run the checks below, and commit the release changes. Build from that clean commit with `python -m build`. Use a matching `v<version>` tag and distribute the wheel and source archive from that build. Every published version identifies one release; increasing `VERSION` makes subsequent releases eligible for `pip install --upgrade`. Development commits sharing a release version still require explicit reinstallation when replacing that same installed version.

## Python scripts

Install the SDK from the repository root on your development machine. It needs Python 3.8 or later. Python 3.8 additionally uses `typing_extensions` for range annotations.

```bash
python -m pip install --upgrade .
```

The `lite3.sdk` package exports `AsyncManagedClient`, `ManagedClient`, immutable `DogAction`, `DogPosture`, `SetAutonomous`, `SetAdaptiveElasticity`, `SetHolding`, `ToggleCrawl`, `ArmJog` and `ArmAction` values, `ActionResult`, `SequenceResult`, `SequenceStatus` and the `ManagedPhase` type alias. It also exports sequence policies and outcome flags, `DevClient`, `DevClientError`, the `Environment` and `ControlMode` type aliases, and dataclasses for structured inputs and responses. Dog action contracts include `DogActionName`, `DogActionStatus`, `DogAutonomousStatus`, `DogSequenceStatus`, `DogSequenceActionStatus` and `DogFeedback`. Use the installed `lite3.sdk` package for Python callers. Robot deployment uses a standalone `lite3` package bundle.

Use client methods and high-level values such as `DogAction`, `ArmJog`, `ArmAction` and `ArmTargets`; the clients manage their own leases and motion sequence numbers. An omitted jog speed resolves to 1 degree per second in `DevClient`, managed clients and `validate_arm_jog`.

Classes and SDK type aliases use PascalCase; functions and methods use snake_case. Update imports and calls that use the previous lower-camel class names. Existing HTTP routes, fields and posture values retain their established spelling.

| Previous name | Current name |
| --- | --- |
| `asyncManagedClient`, `managedClient`, `devClient` | `AsyncManagedClient`, `ManagedClient`, `DevClient` |
| `dogAction`, `dogPosture` | `DogAction`, `DogPosture` |
| `armJog`, `armAction`, `armTargets`, `deg`, `rad` | `ArmJog`, `ArmAction`, `ArmTargets`, `Deg`, `Rad` |
| Managed `setAutonomous()` | `run(SetAutonomous(...))` |
| Managed `standUp()`, `standUpIfNot()` | `run(DogPosture('standUp'))`, `run(DogPosture('standUpIfNot'))` |
| Managed `lieDown()`, `lieDownIfNot()` | `run(DogPosture('lieDown'))`, `run(DogPosture('lieDownIfNot'))` |

The old SDK class names and camel-case method names have been removed. Pickled objects that refer to old class paths need migration before loading with this SDK.

Use the installed `lite3-launcher` command for deployment and tunnels. It uses the bundled server modules, browser assets and remote helpers. The console loads its observation client from `/static/console.js`. The separate `/static/dev_client.js` remains available to programmatic clients.

### Managed actions and sequences

Use `await robot.run(action)` or `await robot.run_sequence(actions, policy=...)`. Each action, including `SetHolding`, accepts a positive, finite `timeout` in seconds (default 30). Set this value on the action. The sequence has no overall timeout. Both managed clients accept `preparation_timeout` for each step and `cleanup_timeout` for each required release or stop recovery. Each defaults to 30 seconds. The [startup hook](user/startup-hook.md) prints dog status, arm status, and camera sources on context entry.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080') as robot:
        result = await robot.run(DogAction('forward', duration=1.0, timeout=15))
        if result.phase != 'completed':
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))

asyncio.run(main())
```

For a single `run`, the client acquires a private lease, prepares the dog with the conditional stand-up operation and waits for fresh standing feedback. Successful consecutive actions share a lease. After a dog timeout the client completes stop recovery and, if policy allows, reacquires control and prepares the next action. The timed-out step runs only once. Consecutive dog actions are submitted as a server-side batch when the policy allows `COMPLETED`; the writer transitions between them as their durations end. Sequences longer than the advertised batch limit use multiple batches under the same lease, with an HTTP and polling interval at each batch boundary. The clients release the lease at the end, join the renewal worker and wait for `dog.phase='disarmed'` before reporting a finished sequence. On interruption they request scoped release before waiting for an in-flight heartbeat. A stop error or estop produces a failure; a superseded action or recovery state produces an indeterminate result. Upgrade older servers before running a multi-step sequence containing dog actions.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction, Allow, COMPLETED

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080') as robot:
        result = await robot.run_sequence(
            [DogAction('forward', speed=0.5, duration=1.0, timeout=3),
             DogAction('turn_left', speed=0.2, duration=0.5, timeout=2)],
            policy=Allow(COMPLETED),
        )
        print(result.status, result.reason, result.cleanup_error)
        for step in result.trace:
            if step is not None:
                print(step.action_id, step.phase, step.reason)

asyncio.run(main())
```

Set each translation speed on its `DogAction`. For example, `DogAction("forward", speed=0.5)` commands 0.5 m/s. The default translation speed is 0.1 m/s.

`await robot.run(SetAutonomous(True))` sends the autonomous-mode command; pass `False` to select manual mode. The argument must be a boolean. The dog must be idle with fresh, stationary lying or standing feedback. The server zeros both control families and checks feedback again before dispatch. This action does not stand the dog or start movement. The client acquires and releases its own lease, waits for the writer and stop cleanup, and returns an `ActionResult`. The result is `commanded_unverified` after the UDP command is sent because available feedback does not confirm the selected mode. Inspect `reason` and `cleanup_error` for other outcomes.

`run(SetHolding(True))` prepares the dog and retains the control lease across later actions. `run(SetHolding(False))` releases it. Closing the client also releases a retained lease. Submit `SetHolding` through `run`; it is unavailable in sequences. An action that leaves the dog lying down is followed by standing preparation while holding remains active. Read the [standing hold guide](user/dog.md#keep-the-dog-standing) before use.

Use `run(SetAdaptiveElasticity(enabled))` for the arm mode command. The operation reports `commanded_unverified` after dispatch. The next action or jog reads a fresh starting pose. See [Adaptive elasticity](R5_DIAGNOSTICS.md#adaptive-elasticity).

`robot.run(ToggleCrawl())` sends one Lite3 crawl/normal toggle. Use `await robot.run(ToggleCrawl())` with `AsyncManagedClient`. The dog must have fresh, stationary standing feedback. If the server is disarmed, the writer selects movement mode before sending the toggle. It does not select a gait during this preparation. The managed client releases its lease after dispatch unless holding is active. A successful result has phase `commanded_unverified`: the server can confirm its UDP write, while available feedback cannot confirm the body height. Each call requests a toggle. Inspect the dog before another call; an uncertain response can mean that the command was sent. The default sequence policy continues after this result.

For control under one lease, use `DevClient.toggle_crawl()` while the dog is standing. The method returns the accepted status. Continue heartbeats and read `dog.crawl_action` until its phase changes from `running`. `completed` means that the writer sent the command; `verified` is always `False`. The explicit client retains its lease, so a caller can inspect the dog before requesting movement or a return toggle. A toggle that starts while the server is disarmed leaves it disarmed; use the normal preparation flow before requesting movement. The existing gait preparation, autonomous velocity behavior, and managed stop cleanup require hardware validation in crawl mode. If feedback reports an unsupported gait, the existing movement checks can reject movement even though a return toggle remains available.

Mode selection is an immediate command, and later posture preparation or movement actions can choose the mode they need. A manual selection blocks raw autonomous velocity while the lease remains active; conditional standing preparation selects autonomous mode for that endpoint. Upgrade the server before using `SetAutonomous`; older servers return a capability fault before the client acquires control. The server status field `dog.autonomous_action` records the latest requested switch and its dispatch outcome; it does not confirm the physical mode.

Policies accept `COMPLETED`, `FAILED`, `TIMED_OUT`, `COMMANDED_UNVERIFIED`, `FAULT`, and `CANCELLED`. Combine flags with `|`. The default, `Disallow(CANCELLED | FAULT)`, permits failed and timed-out actions. Use `Allow(COMPLETED)` to require completion at each step. Explicit cancellation, uncertain control and unresolved cleanup prevent continuation.

`SequenceResult.status` is a `SequenceStatus`: `FINISHED`, `STOPPED_BY_POLICY`, `INTERRUPTED`, `TIMED_OUT`, `FAILED` or `INDETERMINATE`. `FINISHED` means all action outcomes passed the policy and cleanup succeeded. `SequenceResult.trace` has one entry per requested action in order; a `None` entry has no recorded action result. `SequenceResult.results` contains the recorded results only. Each `ActionResult` carries its own `phase`, `action_id`, `reason`, and available full `status` and arm `operation` evidence. Sequence cleanup errors appear in `SequenceResult.cleanup_error`; a single `run()` reports cleanup failure in `ActionResult.cleanup_error`. A capability preflight failure reports `FAILED` and a trace of `None` entries.

For a dog batch, the status is a shared server snapshot: use `dog.sequence.actions` and each `action_id` to inspect individual records; `dog.action` shows the latest action. Preparation includes lease waiting, readiness and the initial arm read. A preparation timeout before submission records a timed-out step and its reason with no action ID. After acknowledgement, the client preserves the ID and available evidence, cancels the arm operation or stops the dog batch, and completes cleanup before applying policy. A lost submission reply can leave the outcome unknown. Invalid static arguments raise `ValueError` or `TypeError` before network access. Treat a lost or mismatched action ID, uncertain submission or transport failure as an unresolved outcome and inspect the result before deciding what to do next.

Use full joint names: `base`, `shoulder`, `elbow`, `wrist`, `hand`. Use `ArmJog(joint, Deg(delta), speed=Deg(speed), tolerance=Deg(1))` to select a 1° completion tolerance; `Rad(...)` is also supported. Targets, speeds, and accelerations in an action use the same unit; tolerance accepts either unit independently and defaults to `Deg(5)`. New actions capture the current SDK default when constructed. Use `set_default_tolerance()` to change that default, or supply an explicit `tolerance=` for one action. An omitted jog speed retains the 1°/s managed default. See [Arm actions and waiting](#arm-actions-and-waiting) for the five-joint completion check.

Completion checks target 20 Hz. Call `set_default_completion_frequency(10)` to select 10 Hz for later executions in the current Python process. Use `get_default_completion_frequency()` to read the setting. Each run captures the setting at its start and sends it with its arm operations. A slow request can reduce the actual rate.

The constructor accepts `owner='python-managed-sdk'`, `request_timeout=0.5`, `read_retries=1`, `poll_interval=None`, `heartbeat_interval=0.4`, `lease_policy='fail'`, `preparation_timeout=30`, `cleanup_timeout=30`, and `startup_hook`. Set `read_retries` to a non-negative integer to choose the retry count for control-read transport failures. Each attempt has its own request timeout and remains subject to the applicable preparation, action, cleanup, or explicit wait deadline. HTTP rejections and invalid responses are returned immediately. Camera reads use a separate transport. The default [startup hook](user/startup-hook.md) reads and prints dog status, arm status, and camera sources before the context body starts. Pass `startup_hook=None` to skip it, or pass a function to replace it. With the polling interval omitted, completion checks use the process default and other status checks use 0.05 seconds. An explicit polling interval selects the SDK status-polling interval; the arm controller query rate still uses the completion-frequency setting. Timing values must be finite and positive; request timeout is at most 1 second, explicit polling and heartbeat intervals at most 0.5 seconds. Resolved connections, TLS and HTTP headers/bodies share each request's budget, including slowly arriving replies. Hostname resolution follows operating-system resolver timeouts; a numeric IP origin avoids that extra wait. Use `lease_policy='wait'` to wait for another controller within the current preparation budget. Capabilities and the stop latch are checked again at step and batch boundaries. One renewal worker serves the shared lease throughout a multi-step sequence. Heartbeats leave raw velocity TTL unchanged.

Cleanup uses the saved token for that run, so a stale token cannot stop or release another owner's session. Release and stop recovery have a separate cleanup budget. A cleanup error can prevent continuation even when the action has a terminal result. A single-action heartbeat HTTP 409 permits a read of the same acknowledged ID to confirm terminal completion. Multi-step sequences treat heartbeat failures as uncertain and halt. Commands are submitted once. Resetting a stop latch, reconnecting an arm session and deciding whether to retry an uncertain action remain explicit caller decisions.

### Async managed actions

`AsyncManagedClient` binds to its first event loop and permits one active run at a time. Its `run()` and `run_sequence()` coroutines allow other tasks to progress while waiting for HTTP responses, action completion and cleanup. In an existing asyncio application, await these methods directly; standalone scripts can start their event loop with `asyncio.run(main())` as shown above.

Calling the thread-safe `robot.cancel()` requests a `cancelled` result. Cancelling the awaiting asyncio Task signals that specific execution and waits for its scoped lease cleanup before propagating `asyncio.CancelledError`; repeated cancellation keeps waiting for cleanup. The client can be reused after that Task finishes. `aclose()` requests cancellation, waits for active work, and permanently rejects new runs. Cancelling `aclose()` also waits for cleanup before propagating cancellation. Keep the event loop running until these awaits finish.

The async client runs HTTP requests and polling in the event loop's default thread executor. Its initial preparation budget includes executor queueing. A queued worker checks cancellation and expiry before its first request. Queueing and operating-system hostname resolution can delay result delivery.

Successful dog runs and completed multi-step sequences include the final stop instruction sequence. Hardware arm completion records the feedback positions and selected tolerance. Timeout, fault, cancellation and uncertain outcomes retain the available server evidence, which may still show a stopping operation. All physical stop verification fields retain their existing meaning.

### Managed observation

Both managed clients provide observation methods. Await them on `AsyncManagedClient`; call them directly on `ManagedClient`. The reads require no control lease and can run while an action is active. This example skips the startup hook:

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None) as robot:
        dog = await robot.get_dog_status()          # includes feedback and action
        arm_status = await robot.get_arm_status()   # metadata and cached feedback
        arm_state = await robot.get_arm_state()     # requests an arm sample
        print(dog.feedback, arm_status.cached_feedback)
        print(arm_state.observed, arm_state.position_deg)

asyncio.run(main())
```

`get_status()` returns the complete `ControlStatus`; `get_dog_status()` and `get_arm_status()` return its dog and arm sections from their own current snapshot. Observed dog feedback can include body-frame and world-frame velocity. `get_arm_state()` requests a fresh hardware sample when an arm gateway is available; inspect `observed` before treating positions as hardware feedback. Cached feedback includes freshness metadata when available. Angular positions ending in `_deg` are in degrees.

Use `get_dog_action_status(action_id)` and `get_arm_operation(operation_id)` to inspect the corresponding operation ID. Unknown IDs and unavailable feedback raise `DevClientError`. Hardware feedback contains the four arm angles and the gripper angle under `hand`.

Observation uses a separate HTTP client with a five-second request timeout so a failed read does not alter the managed action's lease. Async requests run in the executor; synchronous requests block the calling thread. Closing either client waits for accepted reads, and async cancellation waits for the read to finish before propagating. Executor queueing and operating-system hostname resolution can extend that time. The arm gateway serializes hardware access, so concurrent live reads can wait behind arm operations. `AsyncManagedClient` binds observations to its event loop. Remove `await` from observation calls on `ManagedClient` when updating an existing program.

### Synchronous compatibility

`ManagedClient` accepts the same constructor arguments and action values as the async client. Its actions and observations block the calling thread. Use `with` or `close()` for cleanup:

```python
from lite3.sdk import DogAction, ManagedClient

with ManagedClient('http://192.168.1.103:8080') as robot:
    result = robot.run(DogAction('forward', duration=1.0, timeout=15))
    if result.phase != 'completed':
        raise RuntimeError((result.phase, result.reason, result.cleanup_error))
```

`cancel()` can signal the active run from another thread. `close()` requests cancellation and waits for cleanup; context exit also closes the client. `KeyboardInterrupt` and other `BaseException` subclasses raised inside a synchronous managed run propagate after cleanup.

### Low-level lifecycle control

`DevClient` retains a private lease and serializes motion requests with increasing sequence numbers. Reads, heartbeats and stop/estop use separate HTTP requests and can run concurrently. Requests have bounded timeouts and refuse redirects. Control reads retry transport failures once by default; `DevClient(url, read_retries=0)` disables those retries. Commands are sent once. Responses and errors are scoped to their originating session. Superseded acquire or motion calls raise `DevClientError`. Call heartbeat while holding a lease, or use `wait_arm_operation()` to renew it during an arm operation wait.

### Target preflight and offline validation

Choose `DevClient(url, target="hardware")` to check the device transport and capabilities before control changes. Acquisition checks both devices because its lease covers both. `DevClient(url)` keeps the existing request lifecycle, with local parameter validation before motion requests.

Acquisition reads status to check the protocol before requesting a lease. With a target selected, it also checks the status against that target before and after acquisition. A rejected acquisition response triggers a release scoped to the returned lease. In target mode, each motion call fetches a fresh status, checks that the same local ownership session is still current, and applies the advertised limits before submitting a command. Stops and heartbeats remain independently callable. The server validates every submitted command against its current state.

`robot.preflight(operation)` sends only a status GET. Pass `status=state` to evaluate an already received snapshot without I/O. It returns `PreflightResult` with `ok`, `operation`, `target`, `status` and `reasons`. Its `parameters` argument accepts `ArmAction`, `ArmJog`, `DogAction`, or `VelocityParameters` to validate motion parameters. Supported operations include `acquire`, the posture routes, `dog/velocity`, `dog/action`, `arm/jog` and `arm/action`.

Arm preflight actions use `Deg(...)` or `Rad(...)`, as do motion methods. The pure `validate_arm_jog` helper accepts numeric degrees.

Preparation and action readiness are separate checks. Starting posture preparation requires fresh feedback confirming a permitted source posture. A timed action requires idle readiness, an owned active lease, enabled actions and fresh standing feedback. Control protocol 10 and `dog.capabilities.actions` are required for timed actions.

Common reason codes include `transport_mismatch`, `control_disabled`, `control_readonly`, `estop_latched`, `control_error`, `capability_unavailable`, `lease_busy`, `lease_required`, `dog_not_disarmed`, `dog_not_ready`, `feedback_unavailable`, `action_running`, `arm_busy`, `stop_in_progress` and `invalid_parameters`. Automatic status/capability blockers raise `PreflightError`, which subclasses `DevClientError` and exposes the decision as `.result`. Its `.status` and `.code` are `None`; local reason codes live in `.result.reasons`. Offline protocol parameter validation raises `DevClientError` before any request; invalid arm angle wrappers or mixed units raise `TypeError` or `ValueError`. Parameter and capability blockers preserve a live local lease. In target mode, fresh status confirming `lease_active=false` clears that session's expired token; reacquisition remains explicit. Public `preflight("acquire")` also blocks an existing or pending local acquisition.

SDK and CLI callers share `validate_dog_action(name, speed=None, duration=1.0)`, `validate_velocity(vx=0, vy=0, yaw=0, ttl=0.3)` and `validate_arm_jog(joint, delta, speed=1)`. They reject non-finite and out-of-range inputs. `validate_dog_action` returns a signed `Velocity` record. Optional `limits`, `capabilities` and `position_deg` apply service bounds. The optional mypy plugin `lite3.sdk.mypy_plugin` checks literal dog speed and `vx` values; computed values are checked at runtime. Parameter docstrings show bounds in editor signature help.

```python
from lite3.sdk import DevClient, validate_dog_action

# Suitable for CLI argument checking before opening a connection.
validate_dog_action("forward", duration=1.0)

with DevClient("http://192.168.1.103:8080", target="hardware") as robot:
    decision = robot.preflight("acquire")
    print(decision.ok, decision.reasons)
```

### Timed action example

`dog_action(name, speed=None, duration=1.0, *, timeout=None, preparation_timeout=None)` returns `ControlStatus` immediately. `forward(duration=1.0, speed=0.1)` and `backward(duration=1.0, speed=0.1)` accept keyword-only speed in m/s. Turns accept speed in rad/s and default to 0.2. The following example keeps the lease alive throughout preparation and execution:

```python
import time
from lite3.sdk import DevClient, DevClientError

with DevClient('http://192.168.1.103:8080', target='hardware') as robot:
    robot.acquire('hardware-demo')
    state = robot.stand_up_if_not()
    deadline = time.monotonic() + 10
    while not robot.preflight('dog/action', status=state).ok:
        if time.monotonic() >= deadline:
            raise TimeoutError(state.dog.feedback.reason)
        time.sleep(0.2)
        state = robot.heartbeat()

    state = robot.forward(duration=1.0, speed=0.5)
    action = state.dog.action
    assert action is not None
    action_id = action.id
    while action.phase == 'running':
        time.sleep(0.1)
        try:
            state = robot.heartbeat()
        except DevClientError as error:
            # Completion can revoke the lease just before this heartbeat arrives.
            latest = robot.status()
            if error.status != 409 or latest.mode != 'hardware':
                raise
            ended = latest.dog.action
            if ended is None or ended.id != action_id or ended.phase == 'running':
                raise
            state = latest
        action = state.dog.action
        assert action is not None
    if action.phase != 'completed':
        raise RuntimeError(action.reason)
    print(action.phase)
```

Normal context exit releases a held lease. When a status or owned response reports a terminal dog action with `lease_active=false`, the SDK forgets that session's lease, so context cleanup needs no release request. A terminal result matching the action acknowledged in that session also clears its lease when another controller now holds control. An HTTP error from a control request also clears the lease belonging to its originating SDK session. Responses from an earlier session cannot clear a newly acquired lease.

`dog_action_status(action_id)` returns `DogActionStatus` for a known ID, including retained results from an earlier session. It sends one lookup request and leaves the SDK's lease and sequence unchanged on success or error. An expired or unknown ID raises `DevClientError` with `status == 404`. Send heartbeats separately when maintaining control. For example, an observer can inspect the `action_id` saved above:

```python
observer = DevClient('http://192.168.1.103:8080')
result = observer.dog_action_status(action_id)
print(result.id, result.phase, result.reason)
```

If an action completes between the last response and context exit, cleanup may receive HTTP 409 when releasing its revoked lease. It then reads status and accepts completion only for the action ID acknowledged in that lease session. This also works when another controller has acquired control. Cleanup sends only its original lease-scoped release and the confirmation read. Transport failures, unconfirmed completion, cancellation and faults remain errors. An explicit `release()` keeps its usual error behavior.

Check `state = robot.status()` and `state.mode` before reading control fields. Every mode returns a full `ControlStatus`. With `hardware` control mode, pass `state.safety_revision` to `robot.reset()` after deciding to reset the observed latch. Then read `arm_state()`. Its `observed` flag identifies controller feedback; `position_deg.hand` contains the reported gripper angle.

Hardware `arm_jog()` returns `ControlStatus` with `arm.operation`. Poll its `operation_id` with `arm_operation(id)` or `wait_arm_operation(id, timeout=10)`, which can renew your lease. `arm_stop()` requests cancellation and releases ownership. Inspect `arm.capabilities` and `arm.motion_enabled` for readiness. [R5 operation lifecycle](R5_DIAGNOSTICS.md#operation-lifecycle)

### Arm actions and waiting

Each `arm_action(targets, timeout=30)` and `arm_jog(..., timeout=30)` begins with a fresh T105 sample. The gateway fills omitted joints from that sample and adds a jog delta to the measured angle. A partial first action, jog, or quintic trajectory can start after reconnect or an elasticity change. By default an absolute action sends one full target when needed. Quintic interpolation starts from the measured pose. Absolute actions default to 10°/s and 10°/s².

Wrap the targets and optional speed and acceleration in `Deg(...)` or all in `Rad(...)`. The SDK converts radians to degrees for the HTTP protocol. CLI arm motion requires `--unit deg` or `--unit rad`. `ArmTargets` must specify at least one joint. Base targets are limited to −180° through 180°, shoulder/elbow/wrist to −90° through 90°, and hand to −45° through 45°. Speed must be greater than 0°/s and less than 360°/s, or greater than 0 and less than 2π rad/s. Values must be finite. Invalid values reject the action without consuming its sequence.

The accepted response includes `arm.operation.operation_id`. After the first fresh read, `action_started` becomes true and the `timeout_s` budget starts. Before the deadline a fresh `move=0` sample after the final write decides completion. At the deadline the gateway stops writing and requests a fresh sample even when `move=1`. All five errors must be within tolerance for `completed`. Otherwise the check returns `failed`. An absolute action already within tolerance can finish with zero writes.

Compare the goal (`target_position_deg`), the last actual write (`commanded_position_deg`), and feedback (`observed_position_deg` and `observed_moving`). Zero writes leave the command empty. An interrupted trajectory can leave an intermediate last command. A completed result can retain `observed_moving=true`. The operation does not verify a physical stop.

A running action rejects another arm action or manual arm jog with HTTP 423. Arm stop, dog stop, estop, release, lease expiry and shutdown cancel subsequent updates. The latest operation retains its terminal snapshot until another action is accepted. After a terminal result a new arm action can start when the gateway is available and the caller owns control. Transport faults require reconnect.

```python
from lite3.sdk import ArmTargets, Deg, DevClient, DevClientTimeout

with DevClient('http://192.168.1.103:8080') as robot:
    robot.acquire('hardware-arm')
    accepted = robot.arm_action(ArmTargets(base=Deg(10), shoulder=Deg(0), elbow=Deg(-5), wrist=Deg(0), hand=Deg(-3)))
    operation = accepted.arm.operation
    assert operation is not None
    try:
        result = robot.wait_arm_operation(operation.operation_id, timeout=5)
    except DevClientTimeout as error:
        print('Wait expired:', error.operation_id, error.operation)
        robot.arm_stop()
    else:
        print(result.phase, result.reason)
```

`wait_arm_operation(id, timeout=None, poll_interval=None, renew_lease=True, heartbeat_interval=0.5)` reads only that ID and returns `completed`, `fault`, `cancelled`, `failed` or `commanded_unverified` unchanged. With no explicit wait limit it follows a hardware target through preparation and the final feedback read. An omitted polling interval uses the current completion-frequency default. Hardware operations include `observed_position_deg`, `observed_moving`, and `tolerance_deg`. Callers should inspect the returned phase. All time arguments must be finite and positive; renewal intervals are limited to one second. An observer can wait without acquiring control, and `renew_lease=False` disables renewal.

Renewal uses only the lease held when waiting begins. A local session change disables further renewal by that wait, which continues observing its original ID. If a heartbeat reports that ownership was revoked, the wait continues observing that ID without renewal. A confirmed cancellation of the operation acknowledged in the current session clears its local lease, allowing normal context cleanup. Observing an older session's cancelled operation preserves a newer lease.

Polling and renewal run synchronously, with sleeps and HTTP socket operations bounded by the remaining wait budget, including repeated receives for slowly delivered headers or bodies. No background renewal survives a return or exception. `DevClientTimeout` subclasses `DevClientError` and `TimeoutError`, and provides `operation_id` plus `operation`, the last validated snapshot for that ID or `None`. A wait timeout retains the local lease for explicit stop/release; the server expires it if no caller continues heartbeats. Other network failures use the existing `DevClientError` rules and can clear the originating session's local lease. Neither waiting nor timeout resubmits motion.

## Verification

`python3 -B scripts/check.py --shell` runs offline syntax, unit and integration checks. `make browser-test` checks observation console behavior. Fakes and loopback cover UDP, serial, SSH and control lifecycle checks.

Dog feedback decoding and predefined actions have offline coverage only. Robot upload configuration, firmware compatibility, physical direction, motion timing and stopping still require hardware acceptance.
For package acceptance, install `.[dev]` in a development virtual environment and run `python -B scripts/check_distribution.py`. It checks SDK types, service return types, source-distribution and wheel provenance, a normal pip upgrade from the pre-refactor `0.7.0` wheel, and an external typed consumer. An empty environment installs the tools with package-index access disabled. It exercises the installed console commands, deployment requests, browser assets and the packaged deployment bundle. `node tests/dev_client_test.js` checks browser command serialization, errors and protocol enforcement. Use Python 3.8–3.12 for `python -B scripts/check.py --device-syntax`; this checks the main robot modules with the Python 3.8 grammar and the standalone arm worker with the Python 3.6 grammar. Device runtime and physical motion acceptance remain separate checks.

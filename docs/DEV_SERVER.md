# Lite3 Dev Server

Dev Server centralizes camera streaming, Lite3 UDP commands and R5 serial feedback. Scripts and the browser call one HTTP service; SSH is used for deployment, tunnels and an optional persistent arm helper. No caller can upload arbitrary programs or send arbitrary robot packets through this API.

The camera viewer is at `/`; the control console is `/control`. The service runs from `~/lite3-dev-server/` as `lite3-dev-server.service`. ROS mode uses the external camera-only `web_video_server`.

The native server prepares the depth, arm and wide-angle cameras in the background. A direct camera read returns the latest available frame and waits for the first frame when a capture is starting. See [camera reads and source selection](CAMERA_STREAM.md#python-camera-sdk).

## Default robot connection

| Setting | Default |
| --- | --- |
| Username | `ysc` |
| Password | `'` (one ASCII single quote) |
| Perception host | `192.168.1.103` |
| Motion control (UDP) | `192.168.1.120:43893` |
| Dog state listener (UDP on the server host) | `43897` |

Use `ysc@192.168.1.103` for SSH. Enter `'` at SSH or sudo password prompts. The camera page is `http://192.168.1.103:8080/`, and the control console is `http://192.168.1.103:8080/control`. All dev server endpoints are available without authentication. The server assumes a secure, trusted network with no public internet access. Do not add authentication to the dev server.

## Environments and control modes

The server and native `view` and `deploy` commands default to `--env dist` with `--control-mode hardware`. That configuration enables hardware commands for both the Lite3 and R5. Use `--env dev` for engineering work. Dev also uses real transport unless you add `--simulate`; simulation requires dev.

Set `--control-mode readonly` to use real camera capture and R5 feedback with motion disabled. Use `--control-mode disabled` to disable the control service. Both environments support these settings. `--simulate` requires `dev` and `hardware` mode.

## Run locally in simulation

After `python -m pip install '.[tools]'`, start the installed command from any directory:

```bash
lite3-sim --port 8080
```

This command uses dev simulation, no camera, and the loopback address `127.0.0.1`. Use `--port 0` to let the operating system choose a free port. The command prints its actual URL. It needs no camera, serial device or SSH. Press Ctrl+C to stop it.

The source entry point also remains available:

Python 3.8+ is recommended for development. No camera, SSH, serial package or robot is needed:

```bash
python3 src/server.py --env dev --simulate --source none --bind 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/control` and acquire control. Simulation runs without a motion UDP socket, arm SSH session or serial port. The console and SDK can use the API as soon as the server is ready.

The console labels the environment separately from control mode. It distinguishes simulated targets, sent commands and observed feedback. Dog action controls show the current action and feedback readiness. Simulation supplies explicitly marked simulated dog feedback. The console exposes arm jog and absolute-target controls in simulation and hardware mode. Camera previews link to the full streaming and source-selection viewer. Camera failure does not disable the control API.

## Deploy on the perception host

The launcher captures and uploads the server, control modules, fixed arm helper and browser assets. It installs/enables the system service without interrupting the running process.

After installing the Python package, use `lite3-deploy` to fetch the upstream branch, deploy the RealSense and ROS2 profile, and restart the service. It checks that robot control is idle and saves a backup of the previous deployment. On macOS and Linux, the development computer needs Python 3.8 or later, Git, `ssh` and `scp`. The perception host needs Python 3 and Bash. The command needs access to the upstream repository and the robot.

```bash
lite3-deploy --dry-run
lite3-deploy
```

The dry run fetches the selected branch and prints the deployment and restart commands. The branch defaults to `main`; use `--branch BRANCH` to select another upstream branch. The default target is `ysc@192.168.1.103` through `ysc@192.168.2.1`. Add `--direct` for a direct connection. Use `--target` or `--jump` to select a different SSH target or jump host. SSH and sudo can ask for passwords.

Add `--verbose` to display executed local Git, launcher, SSH and SCP commands on standard error with a `[command]` prefix. Terminal output uses colors when supported; set `NO_COLOR=1` to disable them.

Deploy from the checkout:

```bash
python3 src/launcher.py deploy ysc@192.168.1.103 \
  --backend v4l2 --device /dev/v4l/by-id/CONFIRMED_RGB_CAMERA \
  --env dist
```

Use the confirmed camera path in place of the example. Use `--backend none` for a service without camera capture. Deployment writes the current launch options to the service unit. For an existing installation, deploy again and check local systemd overrides for obsolete options. Once ready to replace the current process, use the launcher on the development computer:

```bash
python3 src/launcher.py service status ysc@192.168.1.103
python3 src/launcher.py service restart ysc@192.168.1.103
python3 src/launcher.py service logs ysc@192.168.1.103
```

Restart reports active legacy units and conflicting listeners for you to resolve using the [service lifecycle guide](CAMERA_STREAM.md#boot-service). It verifies systemd and HTTP readiness, including camera-free instances. Add the matching `--remote-port` for custom ports, and use `--expect-build` with the identifier printed by deploy to verify the target code. Deployment leaves the current process running until explicit activation.

From the development computer:

```bash
python3 src/launcher.py view ysc@192.168.1.103 --backend v4l2 \
  --device /dev/v4l/by-id/CONFIRMED_RGB_CAMERA --console
```

Use `--jump ysc@192.168.2.1` if needed, or existing automatic macOS route selection. This opens the console through the local SSH tunnel. Closing this tunnel does not stop the shared server. Lease and command expiry still apply. `view` requires a control-capable listener to report the requested environment, simulation setting, control mode and arm capability. Restart with the requested settings or select a different server port when those settings differ. A reused server keeps its camera configuration. Every native view requires the current camera and development protocol headers. Deploy and restart a listener that lacks either header.

For an already configured service, use `--existing-only` to connect with its current settings:

```bash
python3 src/launcher.py view ysc@192.168.1.103 --existing-only --console

# Keep this command running; use the printed URL from a second terminal or application.
python3 src/launcher.py view ysc@192.168.1.103 --existing-only --url-only \
  --local-port 18081 --remote-port 8080
```

Pass the second command's URL to `DevClient`, for example `DevClient("http://127.0.0.1:18081/")`. The tunnel checks `/healthz` for compatible camera and development protocol headers before printing a URL or opening the console. HTTP 503 is accepted because the control API remains available during camera outages. The check uses the service's existing environment, simulation, control and arm settings. Server launch options are rejected in this mode. `--no-open` keeps the readiness check and prints the usual viewer message; `--url-only` prints just the URL to stdout and skips browser opening. Both retain the foreground tunnel until Ctrl+C. See [timeouts and connection failures](CAMERA_STREAM.md#connect-to-an-existing-service).

## Hardware capabilities

For deployment acceptance with **no motion output**, use `--control-mode readonly` with both `deploy` and `view`. This mode provides real camera streams and explicit R5 feedback reads. It rejects ownership and motion actions without opening a dog UDP socket, including on shutdown. Check `/api/status` reports `readonly` after explicitly restarting the service. Serial opening can still affect a controller's reset lines, so use the verified DTR/RTS configuration and an unoccupied device. The service needs access to the serial device group (on Ubuntu, a service-only `SupplementaryGroups=dialout` drop-in can provide it without changing the login account).

Dog and R5 hardware output are available together with the default `hardware` control mode in `dist` and `dev`. The default motion target is `192.168.1.120:43893`. Use `--dog-host 192.168.1.120` to set the same host explicitly. The default serial device is `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`. Use `--arm-device` to select a confirmed serial node. The service account needs serial permissions and pySerial and runs without interactive sudo.

Timed dog actions additionally require measured state uploads. The service owns a passive UDP listener on `--dog-state-port 43897` and accepts state packets only from the configured `--dog-host`. Configure the robot's upload destination to the server host and this UDP port, with the matching route and firewall access. Changing the listener port also requires changing the robot's upload destination. The listener sends no subscription or configuration commands to the robot.

Use `python3 src/launcher.py doctor ysc@192.168.1.103` for a [read-only deployment report](CAMERA_STREAM.md). It distinguishes UDP bind conflicts, missing feedback and stale feedback, and reports bundle versions, RGB ownership and serial permissions. Its `OPTIONS /api/diagnostics` snapshot reads cached control/camera state without expiring a lease or opening serial. Legacy servers reject OPTIONS without reading control status. The snapshot includes schema version `1` and startup process identity/configuration; it remains available with the camera disabled or unhealthy. Current servers also expose the snapshot through `GET /api/diagnostics`.

For coexistence with an existing ROS receiver on UDP 43897, add `--dog-state-interface eth0` to deployment (use the actual interface receiving motion-host uploads). This selects Linux `AF_PACKET` capture of incoming unicast packet copies. ROS keeps its UDP listener and receives the original packets. The dev-server's receiver sends no packets and changes no ROS, routing or firewall settings. The source IP and destination port still come from `--dog-host` and `--dog-state-port`.

```sh
python3 src/launcher.py deploy ysc@192.168.1.103 --backend realsense \
  --wide-angle-host 192.168.1.120 --dog-state-interface eth0
python3 src/launcher.py service restart ysc@192.168.1.103
```

The installer grants `CAP_NET_RAW` when capture is selected for real hardware dog control, bounds the service capabilities to that capability, and keeps it running as the deployment user. Manual launches need equivalent permission. A kernel socket filter selects the robot's state uploads; the receiver checks the interface's local IPv4 destinations, IPv4/UDP lengths and checksums, and rejects fragmented traffic. Its existing 0.5-second freshness limit includes capture-queue delays. Missing permission or stopped uploads leave timed actions unavailable with a reason in `dog.feedback.reason`. Transient interface failures retry once per second and refresh local addresses on reopen; restart the service after changing interface addresses while capture is running. `/api/diagnostics` reports the selected interface in `runtime.config.dog_state_interface`.

With the interface option omitted, the default exclusive UDP listener requires a free port. An occupied port leaves posture changes and predefined actions unavailable; camera and HTTP service continue operating. Posture requests require fresh measured state. Stop remains available without posture feedback.

The decoder accepts two exact `0x0901` layouts: the legacy 200-byte `RobotState` in a 212-byte upload, and the modern 208-byte structure in a 220-byte upload. The legacy layout uses four-byte packing and has no policy field; its offsets are covered by a real sz0udr capture. The modern layout follows the pinned upstream [Lite3_ROS protocol.hpp](https://github.com/DeepRoboticsLab/Lite3_ROS/blob/e4ab5dc1c7f3ff46274162a1ef302253936578aa/src/transfer/include/protocol.hpp#L29-L55). Header size and actual length must agree. Both layouts require fresh, balanced standing feedback before enabling a timed action. Flat gait states 0, 4 and 5 are recognized; each operation checks its required gait.

The legacy startup report `basic_state=98` exposes `initialization="awaiting_first_stand"`, with `posture="unknown"` and `motion_ready=false`. On the inspected Deeprcs 2.0.153 firmware, this value masks posture while `first_back_zero_flag` is clear; the stand command handler sets that flag before physical completion. A fresh, balanced, stationary legacy report with gait 0 can therefore authorize one standing request. Both lying requests still require a known posture. The writer rechecks the same source immediately before dispatch and waits for newer stationary standing feedback before enabling movement. Native 208-byte state 98 remains unsupported. Wire layout recognition does not identify firmware version; the cold-start transition still requires hardware acceptance testing on each deployed firmware.

Rejections include the posture stage, raw state values, feedback age and initialization state. Connection failures produce a separate logged diagnosis with SSH tunnel guidance. HTTP posture conflicts retain the server diagnosis.

R5 is attached by USB to the perception host. Normally the server owns serial locally, avoiding per-command SSH. If the server runs on another Linux host and needs remote serial access to the perception host, configure `--arm-host ysc@192.168.1.103` with verified OpenSSH configuration/known hosts and noninteractive authentication. One fixed persistent helper handles serialized queries and target writes. Opening serial occurs on the first arm read or action; no background scan or automatic reconnect opens it. A failed session requires explicit `arm/reconnect` before another read or action. DTR/RTS are cleared before opening; opening may still reset a controller, so confirm its behavior on the device. Exclusive serial locking does not prevent unrelated software that ignores locks.

Hardware R5 motion uses the same shared control lease as the dog in normal `hardware` mode. Five-axis targets and jogs use local serial or the configured SSH host. The first hardware action must explicitly specify all five joint targets. [R5 hardware control](R5_DIAGNOSTICS.md)

The R5 helper sends `{"T":105}` and validates `T=1051` replies. It converts controller feedback from radians to degrees. SDK `position_deg` records expose `base`, `shoulder`, `elbow`, `wrist` and `hand`; simulation reports targets for the same five joints.

## Control lifecycle and limits

1. Acquire the sole control lease. It expires after two seconds without heartbeat.
2. Explicitly prepare the dog using `dog/stand-up` from a confirmed lying posture, or `dog/stand-up-if-not` to accept an already standing dog. A needed posture change sends `(0x21010202, 0, 0)` once, waits for fresh target feedback received after dispatch, then configures movement mode, low-speed gait and autonomous mode. Continue renewing the lease while preparing. `dog.phase == "ready"` includes observed standing and completion of the mode sequence. The entire posture operation has a 10-second server deadline; simulation models the physical transition as five seconds.
3. Start one predefined action, or send bounded velocities with increasing sequence numbers and a short TTL (at most 0.5 seconds). Renewing a lease leaves both the action duration and velocity TTL unchanged.
4. Stop/release, expired lease or command, communication failure and service shutdown cancel pending motion and stand stages. A stop revokes the lease, so subsequent movement requires reacquiring and preparing again.
5. Software emergency stop latches and rejects motion. Explicit reset with the currently observed `safety_revision` clears the latch; it does not reacquire control or resume movement.

| Field | Server limit | Meaning |
| --- | --- | --- |
| `vx` | ±0.2 m/s | Native forward velocity |
| `vy` | ±0.1 m/s | Native lateral velocity |
| `yaw` | ±0.3 rad/s | Native yaw rate |
| `ttl` | >0, ≤0.5 s | Command lifetime using server monotonic time |
| `set_speed` level | `low`, `medium`, `high` | Nominal forward/backward maximum 0.5, 1.3, 2.5 m/s; default low |
| Action turn `speed` | >0, ≤0.3 rad/s | Positive speed for left/right turns |
| Action `duration` | >0, ≤10 s | Monotonic lifetime from the first nonzero movement output |
| Arm joints | finite values | Absolute targets or relative jogs on `base`, `shoulder`, `elbow`, `wrist`, `hand` |
| Arm `speed`, `duration` | finite and >0 | Requested jog speed and target duration |

Limits reject out-of-range inputs, boolean values, NaN/infinity, unknown fields/actions, stale sequences and wrong/expired leases. Raw lateral/yaw values retain the native sign convention. Timed `forward` and `backward` use the selected flat gait in manual mode with signed forward-axis values +32767 and −32767. Turns use autonomous velocity: `turn_left` maps to negative native `yaw`, and `turn_right` maps to positive native `yaw`. The yaw mapping follows the sign conversion in the pinned upstream [Lite3_ROS Jetson2Motion.cpp](https://github.com/DeepRoboticsLab/Lite3_ROS/blob/e4ab5dc1c7f3ff46274162a1ef302253936578aa/src/transfer/src/Jetson2Motion.cpp#L383-L386).

### Predefined dog actions

The selected forward/backward gear lives in server memory. `set_speed()` defaults to `low`; accepted values are exactly `low`, `medium` and `high`, with nominal maximum speeds 0.5, 1.3 and 2.5 m/s. Setting requires an idle valid lease, increasing sequence and normal control permissions. It records the selection in `disarmed` or `ready` without posture preparation or walking. Stop, release and later leases preserve the setting; service restart restores low.

Before translating, the writer zeros all manual and autonomous axes, sends movement mode, the selected flat gait and manual mode, and waits for a stationary sample newer than the gait command. Gait codes are 0 (low), 4 (medium) and 5 (high). Turning uses low gait and autonomous mode. The nominal gear speeds come from the manufacturer; actual speed, backward behavior and stopping distance still require hardware acceptance.

`dog.capabilities.actions` publishes each supported action's native `axis`, `sign`, `max_speed` and `speed_unit`; `dog.capabilities.max_duration` publishes the duration bound in seconds. `dog.capabilities.max_sequence_actions` gives the maximum number of actions accepted in one continuous batch. `dog.capabilities.speed_levels` publishes the nominal maximum for each gear, and `dog.speed_level` reports the selection. Translation `max_speed` follows that selection. `dog.limits` continues to describe the velocity endpoint. Capability metadata describes supported parameters, while `actions_enabled` describes current readiness.

While an action runs, the server continues checking fresh suitable feedback and accepts `motion_state` 0 or 1. Missing, stale or unsuitable feedback stops the action. `dog.raw_velocity_ready` indicates whether fresh suitable feedback and the current autonomous mode permit a new raw velocity request. After a manual translation batch, call `stand_up_if_not()` to prepare that mode before sending raw velocity. The duration begins with the first nonzero movement output; manual translation uses a 25 Hz writer and autonomous turning uses 20 Hz. A second action or raw velocity request cannot replace an active action. Keep sending lease heartbeats until the action ends; lease expiry takes precedence over the requested duration. The browser and low-level `DevClient` require explicit acquisition, preparation and heartbeats. Both managed clients handle those steps automatically.

`dog.action` is null before the first action. Thereafter it contains `id`, `name`, `speed`, `speed_level`, `duration`, `phase`, `reason` and `remaining_s`. Translations record the accepted gear and its nominal speed; turns have `speed_level=null` and report rad/s. The phase is `running`, `completed`, `cancelled` or `fault`. A standalone `dog/action` completion runs the bounded stop sequence and revokes ownership. Inspect the terminal phase and reason before proceeding. Reported completion describes the server's timed command lifecycle; physical stopping remains unverified.

`dog/action/sequence` accepts 1–128 consecutive dog actions and validates the whole batch before starting. The first action requires fresh standing feedback. At each transition the writer checks fresh motion-ready feedback, accepts standing or walking, clears axes no longer in use, and changes output without a client round trip. Adjacent translations in the same gear reuse their mode. A translation/turn boundary first zeros both command families, selects the required gait and manual/autonomous mode, then waits for fresh stationary gait feedback. Each preparation has a three-second deadline; action duration starts with its first nonzero output. `dog.sequence` reports the batch ID, phase and ordered action records; an action awaiting its turn has phase `queued`. On successful completion, the writer sends zero velocity, records its server-monotonic `zeroed_at` time, returns the dog to `ready` and retains the lease. The caller must keep the lease alive while needed and release it when finished. Failure, lease expiry, cancellation and estop stop further actions. Each active or completed action also has an ordinary action ID for lookup.

If connectivity is lost while a cancellation or release is being sent, lease expiry or the batch deadline stops the server. Queued actions can begin before either guard fires. Physical stopping remains unverified.

Every batch requires a future `deadline_monotonic` in the server's clock domain, at most one hour from submission. `GET /api/status` includes a `server_monotonic` snapshot for deriving this deadline without synchronized wall clocks. The managed SDK combines that snapshot with its remaining execution time; network transit makes the server deadline conservative. The writer stops the batch when that deadline expires, even if the client cannot send release. A continuation submitted within two seconds may identify the immediately preceding completed batch with `continue_from` while feedback still reports walking. Intervening arm, posture, speed-selection or velocity commands invalidate that continuation.

Keep the returned action `id` to query it through `POST /api/dog/action/status` after another action starts or control changes hands. The lookup returns the active action or a retained terminal snapshot with the original ID, parameters, phase and reason. The process retains at most 128 terminal records for 300 seconds from each terminal transition, evicting the oldest completions first. Reads leave that retention deadline unchanged. Running actions remain queryable independently of these limits. Unknown, evicted or expired IDs return HTTP 404 with `code: "not_found"`; restarting the process clears history. The global `dog.action` summary continues to show the current or most recent action, including its terminal state after lookup retention expires.

An action lookup requires only the ID and leaves leases, control sequences, action timing and motion unchanged. The writer remains responsible for advancing deadlines and stopping motion. A lookup can briefly report `running` with `remaining_s=0` while the writer processes a due deadline.

Dog sends use the stock little-endian `<III` and `<IIId` formats. An independent worker maintains heartbeat and movement output at 25 Hz for manual translation and 20 Hz for autonomous velocity. Every hardware dog stop path, including release, expiry and shutdown, repeats ten bounded bursts. Each burst first attempts the vendor's voice cancellation (`0x21010C0A`, value `0`) to clear legacy voice actions from other controllers, then heartbeat, zeros for all three manual joystick axes and all three autonomous velocity components, and stationary packets. Each packet is attempted independently, including when cancellation fails. Posture changes always use `0x21010202`; this service never starts a voice action. Stop and cancellation never send a posture toggle. There is no UDP acknowledgement; a successful send does not prove execution or physical stop. The separate soft-estop and torque-release opcodes remain unused.

Software emergency stop latches motion and requests cancellation. Dog hardware mode attempts the bounded zero-velocity and stationary burst. R5 cancellation prevents new target submissions; a target already in transit may still reach the controller. The service cannot verify that the arm has stopped. OS stalls, process termination, power loss or controller failure can defeat software stopping. Retain the physical stop procedure and clear operating space. Command TTL is a server deadline. Physical stopping remains unverified.

## Posture functions

`DevClient`, `ManagedClient`, `AsyncManagedClient` and the browser client expose these methods:

| Method | Required starting posture | Already at target |
| --- | --- | --- |
| `stand_up()` | Lying down | Error directing the caller to `stand_up_if_not()` |
| `stand_up_if_not()` | Lying or standing | Preserve posture and finish any required movement preparation |
| `lie_down()` | Standing still | Error directing the caller to `lie_down_if_not()` |
| `lie_down_if_not()` | Lying or standing | Succeed without a toggle |

The server checks fresh feedback when accepting the request and again immediately before the toggle. `dog.feedback.posture` is `lying`, `standing` or `unknown`. Lying requires basic state `1`; standing requires basic state `6`. Both require stationary, balanced feedback no older than 0.5 seconds. Standing posture classification is independent of gait; translation execution requires its selected flat gait, while raw velocity and turns use low-speed gait. Missing, stale, moving, transitional or unrecognized feedback rejects posture operations, including conditional calls. The verified legacy cold-start state `98` is an initialization source that can authorize standing only, under the guards described above; its posture stays `unknown`. Native 208-byte state `98` remains rejected. Lease and posture deadlines are checked again under the feedback lock at the toggle write. Standing preparation also requires a standing sample newer than its low-gait command.

Posture requests return status immediately. `dog.posture_action` contains `id`, `name`, `phase` (`running`, `completed`, `cancelled`, `fault`) and `reason`. Direct clients must maintain their lease and poll this operation. The server requires a newer `sample_monotonic` than the send time to confirm an actual transition. A timeout or uncertain send ends the operation without replaying the toggle. A completed lying operation leaves the direct caller's lease active. Stop and release preserve physical posture; `dog.phase='disarmed'` describes control ownership/readiness.

Strict direct calls raise `DevClientError` on HTTP 409, or `PreflightError` when a configured target detects the conflict before POST. Managed calls follow the existing `ActionResult` convention: rejection produces `phase='fault'` with the conditional-method hint in `reason`. Their timeout includes acquisition, observation and cleanup; async calls support task cancellation. The existing `stand()` method and `/api/dog/stand` now have strict semantics and reject an already standing dog. Updated client aliases use the new `/api/dog/stand-up` route, so an older server rejects the request without entering its legacy voice-start path. Upgrade the server before using these clients. Replace repeated preparation calls with explicit `stand_up_if_not()` calls.

```python
async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
    result = await robot.stand_up_if_not(timeout=15)
    if result.phase != 'completed':
        raise RuntimeError(result.reason)
    result = await robot.lie_down(timeout=15)
```

For sequences, use `DogPosture('standUp')`, `DogPosture('standUpIfNot')`, `DogPosture('lieDown')` or `DogPosture('lieDownIfNot')` alongside `DogAction` and `ArmJog`. Multi-step managed sequences retain one lease. At a boundary from a dog action to an arm or posture step, the client waits for zero-velocity writes and fresh stationary feedback sampled afterward. A later dog action prepares again if the posture step left the dog unprepared. Simulation retains posture across stop/release, so strict repeated requests fail just as they do with observed hardware feedback.

## HTTP contract

All camera and control endpoints use anonymous trusted-LAN access. `GET /api/status` is public and returns `environment`, `mode`, latch, lease occupancy, dog phase, limits and arm capability. `dog.simulated` and `arm.simulated` identify simulated transport. The lease ID is omitted. Pass the opaque `safety_revision` observed by the operator to reset. Every emergency stop, newly latched transport fault and successful reset changes it, so a delayed reset cannot clear a newer latch. Every control POST requires `Content-Type: application/json`, one bounded Content-Length and an object body. The body limit is 4096 bytes, or 16384 bytes for `dog/action/sequence`. Browser requests with an Origin must match the server origin.

`dog.stop_revision` identifies the latest stop attempt and changes when a new stop begins. Its initial value is `null`.

Arm status includes `connected`, `reconnect_required`, `targets_initialized`, `hardware_capabilities`, `hardware_operation` and `cached_feedback`. The Python SDK also exposes the hardware capability and operation under `arm.capabilities` and `arm.operation`. The cache is `null` until a sample exists; samples include source, query time, age and freshness. Use `arm_state()` for a live sample. Hardware feedback and commanded targets are reported separately. See [R5 hardware control](R5_DIAGNOSTICS.md).

| POST path | JSON body |
| --- | --- |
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
| `/api/dog/set-speed` | `{"lease":"...","seq":2,"level":"medium"}`; level defaults to `low`; returns control status synchronously |
| `/api/dog/set-autonomous` | `{"lease":"...","seq":2,"enabled":true}`; returns `dog.autonomous_action`, which tracks writer dispatch |
| `/api/dog/action` | `{"lease":"...","seq":3,"name":"forward","duration":1.0}`; translations reject a `speed` field; turns additionally require positive `speed` in rad/s; returns control status immediately |
| `/api/dog/action/sequence` | `{"lease":"...","seq":4,"deadline_monotonic":12345.0,"actions":[{"name":"forward","duration":1.0},{"name":"turn_left","speed":0.2,"duration":0.5}]}`; deadline uses `server_monotonic` from status; returns `dog.sequence` |
| `/api/dog/action/status` | `{"id":"<action_id>"}`; ID must be a string of 1–128 characters; returns `DogActionStatus` without a lease or sequence |
| `/api/dog/stop` | `{}` for an observer stop, or current `lease`; a stale supplied lease is rejected |
| `/api/arm/jog` | `{"lease":"...","seq":3,"joint":"e","delta":1,"speed":2,"tolerance":1}`; relative degrees on any of the five joints. Hardware returns an asynchronous operation. |
| `/api/arm/action` | `{"lease":"...","seq":4,"targets":{"b":10,"s":0,"e":0,"w":0,"h":-5},"duration":3,"speed":10,"acceleration":10,"tolerance":1}`; absolute degrees and positive finite seconds. The first hardware action requires all five targets. Speed, acceleration and the nonnegative degree tolerance are optional; tolerance defaults to 1°. |
| `/api/arm/state` | `{}`; explicit hardware serial query or simulated state |
| `/api/arm/reconnect` | `{}`; clear a failed read session and leave the transport unopened until the next read. The next hardware action must provide all five targets after reconnect. |
| `/api/arm/operation` | `{"id":"<operation_id>"}`; read the current/latest matching simulated or hardware operation without a lease. Unknown or superseded IDs return 404. |
| `/api/arm/stop` | `{}` for an observer stop, or `{"lease":"..."}` for the current owner. Requests cancellation, revokes the shared lease and returns control status. |

Success is HTTP 200; validation 400, origin 403, missing action 404, ownership conflicts 409, too-large body 413, safety latch/capability block 423, transport/unavailable 503. Error bodies contain `error`. POST requests are never automatically retried. A transport failure can mean an operation was accepted but the response was lost; reacquire only after inspecting status and taking appropriate stop action.

Control-service errors also carry an optional stable `code`: `invalid_request`, `not_found`, `conflict`, `locked` or `unavailable`. The HTTP adapter maps these to 400, 404, 409, 423 and 503. Other errors can contain only the `error` string. SDK callers can inspect `DevClientError.status`, `DevClientError.code` and the error message. A code is retained only when the protocol header and complete error envelope validate; missing, empty or untrusted codes yield `None`. Existing HTTP status and message fallback behavior is preserved.

### Protocol contract

Responses must advertise exactly one `X-Lite3-Dev-Protocol: 3` header. The Python SDK and browser client reject missing, empty, ambiguous or different protocol values. A failed check never replays a command. Update the server, SDK and browser assets together.

SDK 0.3.0 introduces the protocol 2 translation contract. Remove `speed` from forward/backward requests and use `SetSpeed(level)` or `DevClient.set_speed(level)` before translating. Numeric `DogAction` translation speed fails offline, and the server rejects old HTTP translation bodies containing `speed` even when a caller bypasses protocol checks. Status includes required `dog.speed_level`, action status includes `speed_level`, and gear-capable services advertise `dog.capabilities.speed_levels`. The independent camera protocol is unchanged.

SDK 0.6.0 requires protocol 3, explicit `Deg(...)` or `Rad(...)` motion values, and a matching updated server. Arm tolerance defaults to `Deg(1)` and can use a different angle wrapper from the motion values. HTTP bodies use numeric degrees.

The Python SDK validates required response fields, nested objects, discriminators and finite numeric values before returning dataclasses. Additional fields require an updated SDK data model. Unknown values of existing enums and missing or incorrectly typed required fields raise `DevClientError`; these changes require an updated contract. Action-ID lookups preserve ownership on validation failure. Validation failures from other requests clear ownership for the originating session, while a newer session remains intact. Keep wire-incompatible changes behind a new protocol version and update the SDK, browser client and contract tests together.

The passive arm fields remain optional in protocol 3. The SDK validates them when present and exports `ArmCommissioning`,
`ArmCachedFeedback` and `ArmObservationStatus`; new hardware operations also expose `ArmHardwareOperation`. Optional attributes are `None` when earlier servers omit them.

`GET /api/status` returns a full `ControlStatus`, including when its mode is `disabled`. Control, dog and arm fields are required. An SDK release version is independent of the HTTP protocol version.

## Control CLI

Installing the SDK with `python -m pip install .` provides `lite3-control`. You can also run `python -m lite3_dev_server`. Both use Python 3.8+; Python 3.8 additionally installs `typing_extensions` for range annotations. `src/launcher.py` continues to provide deployment and SSH tunnels.

```bash
lite3-control --help
lite3-control --url http://127.0.0.1:8080
lite3-control --url http://127.0.0.1:8080 status
```

The default command reads `/api/status`. It acquires no lease and opens no R5 serial session. The default URL is `http://127.0.0.1:8080`. Common options can appear before or after the subcommand. To check a target explicitly, add `--transport simulated` or `--transport real`; a mismatch fails before acquisition or control requests.

Start the local `--env dev --simulate` server described above, then run a timed action:

```bash
lite3-control --transport simulated dog set-speed --level medium --dry-run
lite3-control --transport simulated dog set-speed --level medium --execute
lite3-control --transport simulated dog forward --duration 1 --dry-run
lite3-control --transport simulated dog forward --duration 1 --execute
lite3-control --transport simulated dog turn_left --speed 0.2 --duration 1 --execute
```

Use `dog set-speed --level low|medium|high` to select a gear; omitting `--level` selects low. This command acquires and releases a lease, validates the acknowledged level, and preserves posture. For `forward` and `backward`, supply `--duration`; the parser rejects `--speed`. For `turn_left` and `turn_right`, supply positive `--speed` in rad/s and `--duration`, with the limits in the table above. An executed timed action acquires one lease, starts stand preparation, waits for fresh standing readiness, submits one action and waits for its terminal result. Lease heartbeats continue through preparation and execution. Cancellation and faults return failure. Further motion requires a new invocation.

Motion and gear selection require both an explicit transport and the full `--execute` flag. Abbreviations such as `--exec` are rejected. `--dry-run` validates arguments and prints the proposed parameters and lifecycle requests using full joint names without connecting, even if `--execute` is also supplied. Lease, sequence and operation-ID placeholders describe values that the SDK supplies during execution. Offline validation cannot establish live capabilities, measured readiness or successful physical movement.

R5 commands expose feedback, absolute targets and jogs:

```bash
lite3-control --transport simulated arm jog elbow --unit deg --delta 1 --speed 2 --execute
lite3-control --url http://127.0.0.1:8080 --transport real arm state
lite3-control --transport real arm operation OPERATION_ID
lite3-control --transport real arm action --unit deg --base 0 --shoulder 0 --elbow 0 --wrist 0 --hand 45 --duration 1 --dry-run
lite3-control --transport real arm jog elbow --unit deg --delta 10 --speed 5 --dry-run
```

`arm state` explicitly requests serial feedback. Motion requires `--execute` and an explicit transport. The CLI polls acknowledged operations while renewing the lease and accepts `--tolerance` in the selected angle unit. Hardware reports `completed` after feedback confirms the requested target within tolerance. Physical stopping remains unverified. [R5 hardware control](R5_DIAGNOSTICS.md)

For recovery after a failed session, run `lite3-control --transport real arm reconnect`. The next read or action opens the transport. Supply all five targets in the next hardware action.

`dog stop`, `arm stop` and `estop` are explicit observer operations and need no lease or `--execute`. Reset requires a revision obtained from status:

```bash
lite3-control dog stop
lite3-control arm stop
lite3-control estop
lite3-control --transport simulated reset --revision OBSERVED_SAFETY_REVISION --execute
```

Every command except help writes one JSON object to stdout. Success has `ok: true`, `command` and `result`; failures have `ok: false`, `command`, `kind` and `error`. A rejected HTTP request can also include `http_status`. Terminal motion failures include the returned state in `result`. Status and dog actions return `ControlStatus`; simulated jogs return their acknowledged `ControlStatus`, and hardware jogs return the terminal `ArmOperation`. The jog result is the operation snapshot; SDK cleanup then releases any remaining lease. Explicit arm queries return the corresponding SDK response. Private lease IDs are omitted. Diagnostics use stderr.

| Exit code | Meaning |
| --- | --- |
| `0` | Successful query, offline validation, or accepted terminal motion result |
| `2` | Invalid arguments, missing full execution flag, or missing motion transport |
| `1` | Transport mismatch, service rejection, failed/cancelled operation, timeout, or cleanup failure |
| `128 + signal` | Interrupted: SIGINT `130`, SIGTERM `143`, SIGHUP `129` where supported |

SIGINT (Ctrl+C), SIGTERM and supported SIGHUP handlers prevent subsequent commands and enter SDK lease cleanup. An in-flight SDK call returns before cleanup, allowing a successful acquisition to record its lease. Repeated signals leave cleanup running. The CLI restores the previous handlers on exit. Cleanup uses the SDK's lease-scoped release; communication errors can leave server lease expiry responsible for cancellation. JSON includes `cleanup_error` when release fails. Physical stopping retains the service's existing limitations.

`--timeout` sets the SDK's HTTP request budget, default 2 seconds and maximum 10. `--wait-timeout` sets a monotonic deadline for each preparation or operation wait, default 15 seconds and maximum 60. The CLI checks deadlines between calls and after responses; a late preparation response fails before action submission. Connection attempts, TLS, sends and response reads share each request's remaining budget. DNS resolution follows operating-system resolver timeouts. Pending calls can delay CLI deadline checks and signal cleanup. Release and a possible completion-confirmation read use the same SDK timeout. Neither flag extends server motion limits or retries a motion request.

## Release and build identity

`VERSION` declares SDK release `0.6.0`, which requires control HTTP protocol `3`. Each release increases this three-part version; compatible releases may share a protocol version.

Built wheels and source distributions contain `_build.json`. It records the release, full source commit, whether the checkout had local changes, and a deterministic SHA-256 build identifier derived from the artifact's source bytes and provenance. Rebuilding a wheel from an unchanged source distribution preserves this information. Changes to its code or `VERSION` produce a new identity with unknown source provenance. Git is needed at build time to establish a source commit; installed wheels and deployed servers can read their metadata without Git.

Install a newer release with a normal upgrade, from its checkout or wheel:

```bash
python -m pip install --upgrade .
# Or install the wheel built from the desired release:
python -m pip install --upgrade dist/lite3_dev_server-0.6.0-py3-none-any.whl
python -c "import lite3_dev_server as sdk; print(sdk.__version__); print(sdk.BUILD_INFO)"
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

The `lite3_dev_server` package exports `AsyncManagedClient`, `ManagedClient`, immutable `DogAction`, `DogPosture`, `SetSpeed`, `ArmJog` and `ArmAction` values, `ActionResult`, `SequenceResult` and the `ManagedPhase` type alias. It also exports `DevClient`, `DevClientError`, the `Environment` and `ControlMode` type aliases, and dataclasses for structured inputs and responses. Dog action contracts include `DogActionName`, `DogActionStatus`, `DogAutonomousStatus`, `DogSequenceStatus`, `DogSequenceActionStatus` and `DogFeedback`; `DogStatus` includes `feedback`, `action`, optional `sequence`, `actions_enabled` and required `speed_level`. `SpeedLevel` is the literal type `low | medium | high`. Use the installed `lite3_dev_server` package for Python callers. Robot deployment uses the standalone server files.

The low-level request dataclasses `AcquireRequest`, `LeaseRequest`, `MotionRequest`, `StopRequest`, `ResetRequest`, `VelocityRequest`, `DogActionRequest`, `SetSpeedRequest`, `DogActionStatusRequest`, `ArmJogRequest`, `ArmOperationRequest` and `ArmActionRequest` are no longer exported. Use client methods and high-level values such as `DogAction`, `ArmJog`, `ArmAction` and `ArmTargets`; the clients manage their own leases and motion sequence numbers. An omitted jog speed now resolves to 1 degree per second in `DevClient`, managed clients and `validate_arm_jog`.

Classes and SDK type aliases use PascalCase; functions and methods use snake_case. Update imports and calls that use the previous lower-camel class names. Existing HTTP routes, fields and posture values retain their established spelling.

| Previous name | Current name |
| --- | --- |
| `asyncManagedClient`, `managedClient`, `devClient` | `AsyncManagedClient`, `ManagedClient`, `DevClient` |
| `dogAction`, `dogPosture`, `setSpeed` | `DogAction`, `DogPosture`, `SetSpeed` |
| `armJog`, `armAction`, `armTargets`, `deg`, `rad` | `ArmJog`, `ArmAction`, `ArmTargets`, `Deg`, `Rad` |
| `setSpeed()`, `setAutonomous()` | `set_speed()`, `set_autonomous()` |
| `standUp()`, `standUpIfNot()` | `stand_up()`, `stand_up_if_not()` |
| `lieDown()`, `lieDownIfNot()` | `lie_down()`, `lie_down_if_not()` |

The old SDK class names and camel-case method names have been removed. Pickled objects that refer to old class paths need migration before loading with this SDK.

Use the installed `lite3-launcher` command or `src/launcher.py` for deployment and tunnels. Both use the bundled server modules, browser assets and remote helpers. The console loads its HTTP client from `/static/dev_client.js`; UI timers and local lease state remain in the control page.

### Managed actions and sequences

Use `AsyncManagedClient` as the default Python interface for robot actions. It provides `await run(action, timeout=30.0)` and `await run_sequence(actions, policy='completed_only', timeout=60.0)`. Supply the sequence policy explicitly. Each call validates its arguments and target capabilities before acquiring control, then runs within a total monotonic deadline that includes waiting for ownership, preparation, execution and dog stop recovery. Use `async with` or `await robot.aclose()` for cleanup. Run these examples against the local `--env dev --simulate` server above:

```python
import asyncio
from lite3_dev_server import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
        result = await robot.run(DogAction('forward', duration=1.0), timeout=15)
        if result.phase != 'completed':
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))

asyncio.run(main())
```

For a single `run`, the client acquires a private lease, prepares the dog with the conditional stand-up operation and waits for fresh standing feedback. A multi-step `run_sequence` retains one lease for the entire sequence. Consecutive dog actions are submitted as a server-side batch; the writer transitions between them as their durations end. Sequences longer than the advertised batch limit use multiple batches under the same lease, with an HTTP and polling interval at each batch boundary. The clients release the lease at the end, join the renewal worker and wait for `dog.phase='disarmed'` before returning `completed`. On interruption they request scoped release before waiting for an in-flight heartbeat. A stop error or estop produces `fault`; a superseded action or recovery state produces `unknown`. Upgrade older servers before running a multi-step sequence containing dog actions.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient, DogAction, SetSpeed

async def main():
    async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
        result = await robot.run_sequence(
            [SetSpeed('medium'), DogAction('forward', duration=1.0),
             DogAction('turn_left', speed=0.2, duration=0.5)],
            policy='completed_only',
            timeout=30,
        )
        print(result.phase, result.reason, result.cleanup_error)
        for step in result.results:
            print(step.action_id, step.phase, step.reason)

asyncio.run(main())
```

`await robot.set_speed("medium")` and `await robot.run(SetSpeed("medium"))` select a gear without posture preparation. In a sequence, setters share the same lease as other steps and require idle output. A selected gear is checked before each later dog batch; an unexpected change faults the sequence.

`await robot.set_autonomous(True)` sends the autonomous-mode command; pass `False` to select manual mode. The argument must be a boolean. The dog must be idle with fresh, stationary lying or standing feedback. The server zeros both control families and checks feedback again before dispatch. This call does not stand the dog or start movement. The client acquires and releases its own lease, waits for the writer and stop cleanup, and returns an `ActionResult`. Simulation reports `completed`; hardware reports `commanded_unverified` after the UDP command is sent because available feedback does not confirm the selected mode. Inspect `reason` and `cleanup_error` for other outcomes.

Mode selection is an immediate command, and later posture preparation or movement actions can choose the mode they need. A manual selection blocks raw autonomous velocity while the lease remains active; `stand_up_if_not()` prepares autonomous mode for that endpoint. Upgrade the server before using `set_autonomous`; older servers return a capability fault before the client acquires control. The server status field `dog.autonomous_action` records the latest requested switch and its dispatch outcome; it does not confirm the physical mode.

Only `completed` advances a sequence. `ActionResult.phase` can also be `cancelled`, `fault`, `timed_out`, `unknown` or `commanded_unverified`; all halt the sequence. An action result carries `action_id`, `reason`, and the available full `status` and arm `operation` evidence. A single `run()` also reports its cleanup failure in `ActionResult.cleanup_error`.

`SequenceResult.results` is the ordered tuple of attempted step results. Sequence cleanup errors appear in `SequenceResult.cleanup_error`; update callers that previously inspected the last step's `cleanup_error`. When cleanup fails after completed steps, the sequence reports `unknown` while those steps retain their supported outcomes. A sequence that already faulted, timed out or was cancelled retains its primary phase and reason alongside any cleanup error. A capability preflight failure returns `fault` with an empty tuple and a reason.

For a dog batch, the status is a shared server snapshot: use `dog.sequence.actions` and each `action_id` to inspect individual records; `dog.action` shows the latest action. Caller cancellation and deadline expiry describe the managed execution outcome; the preserved server evidence can still show an arm operation stopping. Invalid static arguments raise `ValueError` or `TypeError` before network access. Treat a lost or mismatched action ID, uncertain submission or transport failure as an unresolved outcome and inspect the result before deciding what to do next.

Use full joint names: `base`, `shoulder`, `elbow`, `wrist`, `hand`. Use `ArmJog(joint, Deg(delta), speed=Deg(speed), tolerance=Deg(1))` for simulated or hardware targets; `Rad(...)` is also supported. Targets, speeds, and accelerations in an action use the same unit; tolerance accepts either unit independently and defaults to `Deg(1)`. An omitted jog speed retains the 1°/s managed default. Simulation updates synchronously and returns `completed`. Hardware requires a complete initial `ArmAction` with all five targets. The server checks two consecutive feedback samples against the requested joints and returns `completed` when both satisfy the tolerance. A `completed_only` sequence halts on `commanded_unverified`, cancellation, timeout, or fault. Physical stopping remains unverified.

The constructor accepts `owner='python-managed-sdk'`, `request_timeout=0.5`, `poll_interval=0.05`, `heartbeat_interval=0.4` and `lease_policy='fail'`. Timing values must be finite and positive; request timeout is at most 1 second, polling and heartbeat intervals at most 0.5 seconds. Resolved connections, TLS and HTTP headers/bodies share each request's budget, including slowly arriving replies. Hostname resolution follows operating-system resolver timeouts; a numeric IP origin avoids that extra wait. Use `lease_policy='wait'` to wait for another controller within the same total deadline. Capabilities and the stop latch are checked again at step and batch boundaries. One renewal worker serves the shared lease throughout a multi-step sequence. Heartbeats leave raw velocity TTL unchanged.

Cleanup uses the saved token for that run, so a stale token cannot stop or release another owner's session. Joining an in-flight heartbeat and attempting release can extend return time past the execution deadline by up to two request timeouts. A single-action heartbeat HTTP 409 permits a read of the same acknowledged ID to confirm terminal completion. Multi-step sequences treat heartbeat failures as uncertain and halt. Commands are submitted once. Resetting a stop latch, reconnecting an arm session and deciding whether to retry an uncertain action remain explicit caller decisions.

### Async managed actions

`AsyncManagedClient` binds to its first event loop and permits one active run at a time. Its `run()` and `run_sequence()` coroutines allow other tasks to progress while waiting for HTTP responses, action completion and cleanup. In an existing asyncio application, await these methods directly; standalone scripts can start their event loop with `asyncio.run(main())` as shown above.

Calling the thread-safe `robot.cancel()` requests a `cancelled` result. Cancelling the awaiting asyncio Task signals that specific execution and waits for its scoped lease cleanup before propagating `asyncio.CancelledError`; repeated cancellation keeps waiting for cleanup. The client can be reused after that Task finishes. `aclose()` requests cancellation, waits for active work, and permanently rejects new runs. Cancelling `aclose()` also waits for cleanup before propagating cancellation. Keep the event loop running until these awaits finish.

The async client runs the shared HTTP/polling engine in the event loop's default thread executor, keeping Python 3.8 support. The execution deadline starts before worker submission and includes executor queueing, preparation, action execution and dog stop recovery. A queued worker checks cancellation and expiry before making its first request. Executor queueing and OS hostname resolution can delay delivery of a result beyond the deadline; the managed HTTP and cleanup budgets apply once the worker runs.

Successful dog runs and completed multi-step sequences include the final stop instruction sequence. Hardware arm completion records the controller-reported positions and selected tolerance. Timeout, fault, cancellation and uncertain outcomes retain the available server evidence, which may still show a stopping operation. All physical stop verification fields retain their existing meaning.

### Managed observation

Both `AsyncManagedClient` and `ManagedClient` provide awaitable observation methods. They require no control lease and can be used while an action is running:

```python
async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
    gear = await robot.get_speed()               # 'low', 'medium' or 'high'
    dog = await robot.get_dog_status()          # includes feedback and action
    arm_status = await robot.get_arm_status()   # metadata and cached feedback
    arm_state = await robot.get_arm_state()      # requests an arm sample
    print(gear, dog.feedback, arm_status.cached_feedback)
    print(arm_state.observed, arm_state.position_deg)
```

`get_status()` returns the complete `ControlStatus`; `get_dog_status()` and `get_arm_status()` return its dog and arm sections from their own current snapshot. `get_speed()` returns the selected gear; measured physical speed is unavailable. `get_arm_state()` requests a fresh hardware sample when an arm gateway is available; inspect `observed` before treating positions as hardware feedback. Simulation returns `observed=False` and its simulated targets. Cached feedback includes freshness metadata when available. Angular positions ending in `_deg` are in degrees.

Use `get_dog_action_status(action_id)` and `get_arm_operation(operation_id)` to inspect the corresponding operation ID. Unknown IDs and unavailable feedback raise `DevClientError`. Hardware feedback contains the four arm angles and the gripper angle under `hand`.

Observation uses a separate HTTP client with a five-second request timeout so a failed read does not alter the managed action's lease. Requests run in the executor; closing either client waits for accepted reads, and cancellation waits for the read to finish before propagating. Executor queueing and operating-system hostname resolution can extend that time. The arm gateway serializes hardware access, so concurrent live reads can wait behind arm operations. As with other asynchronous methods, `AsyncManagedClient` binds observations to its event loop. For `ManagedClient`, its action methods remain synchronous and its observation methods are awaited inside an event loop.

### Synchronous compatibility

`ManagedClient` remains available for synchronous applications and existing callers. It accepts the same constructor arguments and action values and returns the same result types. Its `run()` and `run_sequence()` methods block the calling thread. Use `with` or `close()` for cleanup:

```python
from lite3_dev_server import DogAction, ManagedClient

with ManagedClient('http://127.0.0.1:8080') as robot:
    result = robot.run(DogAction('forward', duration=1.0), timeout=15)
    if result.phase != 'completed':
        raise RuntimeError((result.phase, result.reason, result.cleanup_error))
```

`cancel()` can signal the active run from another thread. `close()` requests cancellation and waits for cleanup; context exit also closes the client. `KeyboardInterrupt` and other `BaseException` subclasses raised inside a synchronous managed run propagate after cleanup.

### Low-level lifecycle control

`DevClient` retains a private lease and serializes motion requests with increasing sequence numbers. Reads, heartbeats and stop/estop use separate HTTP requests and can run concurrently. Requests have bounded timeouts, refuse redirects and never retry motion. Responses and errors are scoped to their originating session. Superseded acquire or motion calls raise `DevClientError`. Call heartbeat while holding a lease, or use `wait_arm_operation()` to renew it during an arm operation wait.

### Target preflight and offline validation

Choose `DevClient(url, target="simulation")` for dev simulation or `DevClient(url, target="hardware")` for real device transport. Both use the service's `hardware` control mode. The SDK checks each requested device's `simulated` field; simulation requires `environment="dev"`. Acquisition checks both device transport flags because its lease covers both devices. `DevClient(url)` keeps the existing request lifecycle, with local parameter validation added before motion requests.

Acquisition reads status to check the protocol before requesting a lease. With a target selected, it also checks the status against that target before and after acquisition. A rejected acquisition response triggers a release scoped to the returned lease. In target mode, each motion call fetches a fresh status, checks that the same local ownership session is still current, and applies the advertised limits before submitting a command. Stops and heartbeats remain independently callable. The server validates every submitted command against its current state.

`robot.preflight(operation)` sends only a status GET. Pass `status=state` to evaluate an already received snapshot without I/O. It returns `PreflightResult` with `ok`, `operation`, `target`, `status` and `reasons`, whose entries contain stable local `code` and readable `message` fields. `parameters=ArmAction(...)`, `ArmJog(...)`, `DogAction(...)`, `SetSpeed(...)`, or `VelocityParameters(...)` additionally validates motion parameters. Supported operations are `acquire`, the five posture routes above, `dog/set-speed`, `dog/velocity`, `dog/action`, `arm/jog` and `arm/action`.

Arm preflight actions use `Deg(...)` or `Rad(...)`, as do motion methods. The pure `validate_arm_jog` helper accepts numeric degrees.

Preparation and action readiness are separate checks. Starting posture preparation requires fresh feedback confirming a permitted source posture. A timed action requires idle readiness, an owned active lease, enabled actions and fresh standing feedback matching the selected transport. `lease_active` alone cannot establish ownership. Control protocol 3 and `dog.speed_level` are required. Gear selection and translations require `dog.capabilities.speed_levels`; missing capability metadata blocks submission.

Common reason codes include `transport_mismatch`, `environment_mismatch`, `control_disabled`, `control_readonly`, `estop_latched`, `control_error`, `capability_unavailable`, `lease_busy`, `lease_required`, `dog_not_disarmed`, `dog_not_ready`, `feedback_unavailable`, `action_running`, `arm_busy`, `stop_in_progress` and `invalid_parameters`. Automatic status/capability blockers raise `PreflightError`, which subclasses `DevClientError` and exposes the decision as `.result`. Its `.status` and `.code` are `None`; local reason codes live in `.result.reasons`. Offline protocol parameter validation raises `DevClientError` before any request; invalid arm angle wrappers or mixed units raise `TypeError` or `ValueError`. Parameter and capability blockers preserve a live local lease. In target mode, fresh status confirming `lease_active=false` clears that session's expired token; reacquisition remains explicit. Public `preflight("acquire")` also blocks an existing or pending local acquisition.

SDK and CLI callers share the exported pure functions `validate_dog_action(name, speed=None, duration=1.0)`, `validate_velocity(vx=0, vy=0, yaw=0, ttl=0.3)` and `validate_arm_jog(joint, delta, speed=1)`. They raise `ValueError` for unsupported directions/joints, booleans, non-finite numbers and out-of-range values. `validate_dog_action` also returns the signed nominal `Velocity` dataclass. Translation validation uses the selected gear capability; supplying numeric translation speed raises `ValueError`. Pass `speed_level` to validate a particular translation gear. Use the validators' optional `limits`, `capabilities` or `position_deg` arguments to apply service bounds; these may tighten the shipped offline limits. Diagnostic arm capabilities additionally apply the 0.1° minimum and five-second travel limit. `check_preflight(state, operation, target, owns_lease=False, parameters=None)` exposes the same pure readiness checks for CLI consumers. Use `owns_lease=True` to check an acquired response or owned motion; prospective acquisition uses `False`.

```python
from lite3_dev_server import DevClient, validate_dog_action

# Suitable for CLI argument checking before opening a connection.
validate_dog_action("forward", duration=1.0)

with DevClient("http://127.0.0.1:8080", target="simulation") as robot:
    decision = robot.preflight("acquire")
    print(decision.ok, decision.reasons)
```

### Timed action example

`dog_action(name, speed=None, duration=1.0)` returns `ControlStatus` immediately. Convenience methods `forward(duration=1.0)` and `backward(duration=1.0)` use the current gear and omit speed from requests. `turn_left(speed=0.2, duration=1.0)` and `turn_right(speed=0.2, duration=1.0)` retain positive rad/s speed; generic `dog_action` defaults turns to 0.2. Call `set_speed(level="low")` with an idle lease to change the gear. The following simulation example keeps the lease alive throughout preparation and execution:

```python
import time
from lite3_dev_server import DevClient, DevClientError

with DevClient('http://127.0.0.1:8080', target='simulation') as robot:
    robot.acquire('offline-demo')
    robot.set_speed('medium')
    state = robot.stand_up_if_not()
    deadline = time.monotonic() + 10
    while not robot.preflight('dog/action', status=state).ok:
        if time.monotonic() >= deadline:
            raise TimeoutError(state.dog.feedback.reason)
        time.sleep(0.2)
        state = robot.heartbeat()

    state = robot.forward(duration=1.0)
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

Run this example against the local `--env dev --simulate` server above. Normal context exit releases a held lease. When a status or owned response reports a terminal dog action with `lease_active=false`, the SDK forgets that session's lease, so context cleanup needs no release request. A terminal result matching the action acknowledged in that session also clears its lease when another controller now holds control. An HTTP error from a control request also clears the lease belonging to its originating SDK session. Responses from an earlier session cannot clear a newly acquired lease.

`dog_action_status(action_id)` returns `DogActionStatus` for a known ID, including retained results from an earlier session. It sends one lookup request and leaves the SDK's lease and sequence unchanged on success or error. An expired or unknown ID raises `DevClientError` with `status == 404`. Send heartbeats separately when maintaining control. For example, an observer can inspect the `action_id` saved above:

```python
observer = DevClient('http://127.0.0.1:8080')
result = observer.dog_action_status(action_id)
print(result.id, result.phase, result.reason)
```

If an action completes between the last response and context exit, cleanup may receive HTTP 409 when releasing its revoked lease. It then reads status and accepts completion only for the action ID acknowledged in that lease session. This also works when another controller has acquired control. Cleanup sends only its original lease-scoped release and the confirmation read. Transport failures, unconfirmed completion, cancellation and faults remain errors. An explicit `release()` keeps its usual error behavior.

Check `state = robot.status()` and `state.mode` before reading control fields. Every mode returns a full `ControlStatus`. With `hardware` control mode, pass `state.safety_revision` to `robot.reset()` after deciding to reset the observed latch. For arm-only simulated development, check `state.environment == "dev"` and `state.arm.simulated` before acquiring a lease and calling `arm_jog('elbow', Deg(1))`. Then read `arm_state()`. Its `observed` flag identifies controller feedback; `position_deg.hand` contains the reported gripper angle.

Hardware `arm_jog()` returns `ControlStatus` with `arm.operation`. Poll its `operation_id` with `arm_operation(id)` or `wait_arm_operation(id, timeout=10)`, which can renew your lease. `arm_stop()` requests cancellation and releases ownership. Inspect `arm.capabilities` and `arm.motion_enabled` for readiness. [R5 operation lifecycle](R5_DIAGNOSTICS.md#operation-lifecycle)

### Simulated arm actions and waiting

With `--env dev --simulate`, one `arm_action(targets, duration)` call submits absolute joint targets. Wrap all targets and optional angular speed and acceleration in `Deg(...)` or all in `Rad(...)`; different units in the same action raise `ValueError`, and unwrapped angular values raise `TypeError`. The SDK emits a `UserWarning` for $0 < |x| < \frac{\pi}{4}$ in `Deg(x)` or $|x| > 4\pi$ in `Rad(x)`. `Deg(0)` does not warn. These warnings do not prevent use. The SDK converts radians to degrees for the HTTP protocol. Omitted speed and acceleration retain their existing degree-based defaults. CLI arm motion requires `--unit deg` or `--unit rad`; the browser requires a unit selection and clears angular inputs when it changes. `ArmTargets` must specify at least one of `base`, `shoulder`, `elbow`, `wrist`, or `hand`. The server validates every target and duration before accepting the group. Base targets are limited to −180° through 180°, shoulder/elbow/wrist to −90° through 90°, and hand to −45° through 45°. Speed is limited to 0 through 360°/s inclusive. Values must be finite and duration must be positive. Invalid members reject the whole action without changing targets or consuming its sequence. The [arm guide](user/arm.md#joint-and-speed-limits) describes jog checks and the optional mypy plugin.

The watchdog linearly advances all supplied targets from their starting values at its 50 ms cadence; omitted axes retain their targets. The accepted response includes `arm.operation.operation_id`. Its `SimulatedArmOperation` reports `kind="simulated_targets"`, `simulated=true`, phase, reason, duration, `elapsed_s`, fractional `progress`, and full `start_position_deg`, `target_position_deg` and `position_deg` records. These values describe simulated targets. `stop_verified` remains false. `ArmOperation` also includes hardware operation snapshots.

A running action rejects another arm action or manual arm jog with HTTP 409. Arm stop, dog stop, estop, release, lease expiry and shutdown cancel subsequent updates. The latest operation retains its terminal snapshot until another action is accepted. Normal completion retains the lease so another arm action can follow.

```python
from lite3_dev_server import ArmTargets, Deg, DevClient, DevClientTimeout

with DevClient('http://127.0.0.1:8080') as robot:
    robot.acquire('simulated-arm')
    accepted = robot.arm_action(ArmTargets(base=Deg(10), elbow=Deg(-5), hand=Deg(-3)), duration=3)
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

`wait_arm_operation(id, timeout=30, poll_interval=0.1, renew_lease=True, heartbeat_interval=0.5)` reads only that ID and returns `completed`, `fault`, `cancelled` or `commanded_unverified` unchanged. Hardware operations include `observed_position_deg` and `tolerance_deg`. Callers should inspect the returned phase. All time arguments must be finite and positive; renewal intervals are limited to one second. An observer can wait without acquiring control, and `renew_lease=False` disables renewal.

Renewal uses only the lease held when waiting begins. A local session change disables further renewal by that wait, which continues observing its original ID. If a heartbeat reports that ownership was revoked, the wait continues observing that ID without renewal. A confirmed cancellation of the operation acknowledged in the current session clears its local lease, allowing normal context cleanup. Observing an older session's cancelled operation preserves a newer lease.

Polling and renewal run synchronously, with sleeps and HTTP socket operations bounded by the remaining wait budget, including repeated receives for slowly delivered headers or bodies. No background renewal survives a return or exception. `DevClientTimeout` subclasses `DevClientError` and `TimeoutError`, and provides `operation_id` plus `operation`, the last validated snapshot for that ID or `None`. A wait timeout retains the local lease for explicit stop/release; the server expires it if no caller continues heartbeats. Other network failures use the existing `DevClientError` rules and can clear the originating session's local lease. Neither waiting nor timeout resubmits motion.

## Simulation in Python tests

The installed `lite3_dev_server_tools.testing` module owns a local server process for each context. Use its URL with the existing SDK in plain Python, unittest or pytest:

```python
from lite3_dev_server import Deg, DevClient
from lite3_dev_server_tools.testing import simulated_server

with simulated_server() as url:
    with DevClient(url) as robot:
        assert robot.status().dog.simulated
        robot.acquire('integration-test')
        robot.arm_jog('elbow', Deg(1))
        assert robot.arm_state().position_deg.elbow == 1
```

Each server binds `127.0.0.1` with port zero. The context reads the server's actual URL, then checks `GET /api/status` and the simulation headers before yielding it. `/healthz` describes camera readiness and can return 503 during camera-free simulation. Multiple contexts can run at the same time with separate ports and state. HTTP checks bypass proxy environment settings.

`simulated_server(startup_timeout=10.0, shutdown_timeout=5.0)` accepts finite, positive timeouts in seconds. Startup exit or timeout raises `RuntimeError` with captured stdout and stderr. Context exit terminates the child and waits for it; if the shutdown timeout expires, it kills and reaps the child. Cleanup also runs when the test raises an exception or receives `KeyboardInterrupt`. Close SDK contexts inside the simulation context so their release requests finish before server shutdown.

The context selects dev simulation without camera capture, serial access or SSH. Test the same API parameters and action sequences as your application. Dog stand preparation, leases, heartbeat requirements and action limits still apply.

## Verification

`python3 -B scripts/check.py --shell` runs offline syntax, unit and integration checks. `make browser-test` includes viewer and dev console behavior. Fakes and loopback cover UDP, serial, SSH and control lifecycle checks.

Dog feedback decoding and predefined actions have offline coverage only. Robot upload configuration, firmware compatibility, physical direction, motion timing and stopping still require hardware acceptance.
For package acceptance, install `.[dev]` in a development virtual environment and run `python -B scripts/check_distribution.py`. It checks SDK and context types, service return types, source-distribution and wheel provenance, a normal pip upgrade from a `0.1.0` fixture, and an external typed consumer. An empty environment installs the tools with package-index access disabled. It exercises the installed console commands, launcher dry runs, browser assets, the Python context and the packaged deployment bundle. `node tests/dev_client_test.js` checks browser command serialization, errors and protocol enforcement. Use Python 3.8–3.12 for `python -B scripts/check.py --device-syntax`; this parses every deployed Python module with the device's Python 3.6 grammar. Device runtime and physical motion acceptance remain separate checks.

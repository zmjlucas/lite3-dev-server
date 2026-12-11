# DEVELOPMENT

Share cameras and bounded robot communications through one development service. The browser console displays robot and camera feedback. The Python SDK provides Lite3 and R5 operations. RealSense/V4L2 camera streaming and existing SSH workflows remain supported; ROS mode remains camera-only.

Native deployment defaults to `dist` with hardware control for both the Lite3 and R5. R5 feedback includes five joint angles; physical stopping remains unverified. [Dev Server guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md) · [R5 hardware control](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md)

Install or upgrade the Python SDK from this checkout with `python -m pip install --upgrade .`. It supports Python 3.8 and later. Python 3.8 also installs `typing_extensions` for range annotations. `lite3.sdk.__version__` and `lite3.sdk.BUILD_INFO` identify the installed release and its source. [Release and running-build checks](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#release-and-build-identity)

Use snake_case for project functions, methods and ordinary variables. Classes and SDK type aliases use PascalCase, and constants use uppercase names. Framework callbacks, third-party APIs and HTTP protocol names follow their external contracts.

Use `AsyncManagedClient` as the default Python interface for robot actions. It handles lease acquisition, preparation, heartbeats, result polling and cleanup. Awaiting an action leaves the event loop available for other work and returns its outcome after cleanup. The default [startup hook](user/startup-hook.md) prints dog status, arm status, and camera sources before the context body starts:

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient('http://192.168.1.103:8080') as robot:
        result = await robot.run(DogAction('forward', duration=1.0))
        if result.phase != 'completed':
            raise RuntimeError((result.phase, result.reason))

asyncio.run(main())
```

Managed sequences use `Disallow(CANCELLED | FAULT)` by default. Use `Allow` or `Disallow` with outcome flags to select which action results advance the sequence. The result has a sequence `status` and a `trace` with one entry for each requested action. Multi-step sequences hold one lease; consecutive dog actions are scheduled together on the server for continuous transitions when the policy permits. The server must advertise `dog.capabilities.max_sequence_actions` for a multi-step sequence containing dog actions. The client waits for the dog's stop instruction sequence before it reports a finished sequence. Physical stopping remains unverified. Cancelling an awaiting Task requests lease-scoped cleanup and waits for it before propagating `CancelledError`. [Async actions, sequences and cancellation](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#managed-actions-and-sequences)

`ManagedClient` remains available for synchronous callers. `DevClient` exposes each HTTP operation for explicit lifecycle control. [Synchronous compatibility](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#synchronous-compatibility) · [Low-level SDK](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#low-level-lifecycle-control)

Select `DevClient(url, target="hardware")` to enable automatic transport and capability checks before acquiring control and submitting motion. Read-only `preflight()` returns structured blockers. Public parameter validators support offline SDK and CLI input checks. [Target preflight and validation](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#target-preflight-and-offline-validation)

Installation provides `lite3-control` (or `python -m lite3.sdk`). Run `lite3-control --help` for commands, or `lite3-control --url http://192.168.1.103:8080` to query status. Motion requires an explicit `--transport real` and the complete `--execute` flag. [CLI examples and exit codes](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#control-cli)

The SDK provides timed `forward`, `backward`, `turn_left` and `turn_right` actions with a numeric speed and duration. Translation speeds use meters per second; turn speeds use radians per second. Actions require control ownership, stand preparation, fresh standing feedback and continuing lease heartbeats. The server receives robot state on UDP `--dog-state-port 43897`. To keep an existing ROS receiver on that port, deploy with `--dog-state-interface eth0` for passive Linux packet copies; the service installer configures the required capability. Both 200-byte and 208-byte state bodies are supported. [ROS coexistence](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#hardware-capabilities) and [action lifecycle](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#predefined-dog-actions).

Use `robot.run(DogPosture('standUp'))` and `robot.run(DogPosture('lieDown'))` for strict managed posture changes. Use `standUpIfNot` or `lieDownIfNot` to accept an already correct posture. `DevClient` retains its direct posture methods. Posture changes use one `0x21010202` toggle guarded by fresh feedback, with completion confirmed from subsequent feedback. Managed timed actions prepare through the conditional stand-up operation when needed. [Posture API and examples](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#posture-functions)

Use `await robot.run(SetAutonomous(True))` or `await robot.run(SetAutonomous(False))` to send an explicit mode switch while the dog is idle. Hardware returns `commanded_unverified` because its physical mode is not observable from the available feedback. Later actions can select the mode they need. [Mode switching](DEV_SERVER.md#managed-actions-and-sequences)

Use `DevClient.dog_action_status(action_id)` to read an active or retained action without a lease. Terminal results remain available for up to 5 minutes and 128 records, including after another action starts.

`arm_action(targets, speed=..., acceleration=...)` accepts absolute joint targets. The first hardware action must provide all five joint targets. Later actions can select `interpolation='quintic'`. Use `wait_arm_operation(id)` to poll and renew an existing lease; hardware returns `completed` after controller feedback confirms the requested joints within the selected tolerance. The default is `Deg(5)`; the [tolerance guide](user/arm.md#set-completion-tolerance) describes the global SDK functions and explicit overrides. See [arm actions and waiting](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#arm-actions-and-waiting).

`CameraClient` provides typed source catalogs and health, JPEG snapshots, and context-managed MJPEG iteration. Managed clients can read named wide-angle, arm and depth camera frames; depth frames include RGB-aligned 16-bit samples. [Python camera examples](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#python-camera-sdk)

The SDK, launcher and server use Rich for log output. The distribution includes `lite3-launcher`. R5 hardware control additionally needs pySerial on its host. The client does not need ROS.

The RealSense/V4L2 viewer has a **Source** dropdown for the Lite3's D435i RGB camera and arm-mounted **SXW USB Camera**. It discovers their usable `/dev/videoN` capture nodes and labels each camera. The motion host's wide-angle camera is also available by default; use `--wide-angle-host IPV4` to select another host. A console source choice applies only to that page. The shared stream selection stays unchanged. See [camera selection](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#switch-camera-sources) and [wide-angle setup](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#lite3-wide-angle-camera).

## Quick start

Connect the computer to the robot network. Install the tools from this checkout, deploy the service, then open the console through an SSH tunnel:

```bash
python -m pip install '.[tools]'
lite3-launcher deploy ysc@192.168.1.103 --direct
lite3-launcher service restart ysc@192.168.1.103 --direct
lite3-launcher view ysc@192.168.1.103 --direct --existing-only --console
```

The console is also available at `http://192.168.1.103:8080/` when the service is reachable directly.

The wheel includes the server modules, remote scripts and browser assets. The `tools` extra adds no dependencies; these tools also ship with a base SDK installation. Hardware dependencies are optional:

| Install from this checkout | Packages selected |
| --- | --- |
| `python -m pip install '.[arm]'` | pySerial for R5 serial control and feedback |
| `python -m pip install '.[camera]'` | NumPy and OpenCV for V4L2 capture |
| `python -m pip install '.[realsense]'` | NumPy, OpenCV and pyrealsense2 for RealSense capture |

Select hardware packages on the capture or serial host. They must support that host's architecture, Python version and vendor SDK. Device-specific vendor installation can still be required. OpenSSH, systemd and camera drivers are system dependencies. The wide-angle camera requires OpenCV with its FFmpeg backend and RTSP timeout support. The deployment bundle requires Python 3.8 or later. The standalone R5 SSH worker supports Python 3.6 or later.

Use these default robot connection values in code and examples:

| Setting | Default |
| --- | --- |
| Username | `ysc` |
| Password | `'` (one ASCII single quote) |
| Perception host | `192.168.1.103` |
| Motion control (UDP) | `192.168.1.120:43893` |

Use `ysc@192.168.1.103` for SSH. Enter `'` at SSH or sudo password prompts. The dev server assumes a secure, trusted network with no public internet access. All endpoints work without authentication. Do not add authentication to the dev server.

The launcher requires Python 3.8 or later. A robot connection also requires OpenSSH (`ssh` and `scp`) and network access to the perception host. Use a maintained Python version for development. Python 3.8 support is for older devices.

The client runs natively on Windows 10/11 and macOS. The perception host still runs Linux with Bash and its camera dependencies. Windows does not need WSL, Git Bash, Make, or ROS to run the client.

```bash
git clone https://github.com/zmjlucas/lite3-dev-server.git
cd lite3-dev-server
python3 -m pip install .
lite3-launcher --help
```

The installed `lite3-launcher` command provides SSH deployment, service management and viewing. Python applications use the `lite3.sdk` HTTP SDK. See the [camera guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md) for all procedures.

If the launcher command is not on PATH, use `python3 -m lite3.tools.launcher` on macOS/Linux or `py -3 -m lite3.tools.launcher` on Windows, followed by the same arguments. Use the Python interpreter that installed the package.

On Windows, use PowerShell:

```powershell
git clone https://github.com/zmjlucas/lite3-dev-server.git
cd lite3-dev-server
py -3 -m pip install .
lite3-launcher --help
Get-Command ssh, scp
lite3-launcher doctor ysc@192.168.1.103
lite3-launcher view ysc@192.168.1.103
# For RealSense or V4L2, deploy before starting that backend:
lite3-launcher deploy ysc@192.168.1.103
lite3-launcher service restart ysc@192.168.1.103
lite3-launcher view ysc@192.168.1.103 --backend realsense
```

If `ssh` or `scp` is missing, install **OpenSSH Client** through Windows Optional Features, then reopen PowerShell. See [Microsoft's OpenSSH installation guide](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse). The local computer needs only the client component.

## Connect to a robot

Connect to the default perception host at `ysc@192.168.1.103`. Before the first connection, check the SSH host key.

```bash
# Check the host, dependencies, camera services, and ROS environment.
lite3-launcher doctor ysc@192.168.1.103

# Use an existing ROS image topic and a compatible web_video_server.
lite3-launcher view ysc@192.168.1.103
```

| Mode | Requirements on the perception host | Command |
| --- | --- | --- |
| ROS (default) | An active image topic, the matching ROS environment, and `web_video_server` | `lite3-launcher view ysc@192.168.1.103` |
| RealSense | A camera that is not in use, compatible `pyrealsense2`, `numpy`, and `cv2` | Run `lite3-launcher deploy ysc@192.168.1.103`. Restart the service, then run `lite3-launcher view ysc@192.168.1.103 --backend realsense`. |
| V4L2 RGB | Linux, OpenCV with V4L2 support, and a confirmed RGB device node that is not in use | Run `lite3-launcher deploy ysc@192.168.1.103 --backend v4l2 --device /dev/video4`. Restart the service, then run `lite3-launcher view ysc@192.168.1.103 --backend v4l2 --device /dev/video4`. |

Restart the boot service with `lite3-launcher service restart ysc@192.168.1.103`. If a detached server owns the port, stop it before the restart; see [Detached and foreground servers](CAMERA_STREAM.md#detached-and-foreground-servers). Replace `/dev/video4` with the host's confirmed RGB device node. Camera dependencies must match the device architecture, Python version, and vendor SDK. The package extras above select optional Python dependencies. The deployed server uses camera and arm packages installed on the device. Deployment also copies the Rich dependencies from the client. The server and test suite require Python 3.8 or later.

On macOS, `doctor`, `deploy`, `service`, and `view` read local routes and Wi-Fi interfaces to select a path to `192.168.1.*` targets. If the target route uses robot Wi-Fi, the launcher connects directly. If the target route uses another interface or gateway, the launcher checks for a direct Wi-Fi link to `192.168.2.1`. If that link is available, the launcher uses `192.168.2.1` as an SSH jump host. When the phone and robot subnets overlap, the launcher uses robot Wi-Fi. The same commands work with robot Wi-Fi alone or with a phone USB hotspot, without changes to system routes.

To select a jump host manually, use `--jump ysc@192.168.2.1`. To use your existing SSH configuration without automatic route selection, use `--direct`.

Automatic selection applies only on macOS when the target is an explicit IPv4 address in `192.168.1.*`. SSH aliases, other subnets, and other operating systems use the existing SSH configuration. After a network change, run the command again. The `deploy` command uploads the server, control modules, arm helper and viewer pages to `~/lite3-dev-server/` and installs/enables the systemd service `lite3-dev-server.service`. The remote host needs systemd and root or sudo access; sudo can prompt in the SSH terminal.

The service starts at every boot without an SSH login, using the deployment account and its Python interpreter. Its defaults are RealSense, port 8080, 640 x 480, 15 fps, and quality 70. For V4L2, deploy with `--backend v4l2 --device /dev/v4l/by-id/NAME`, replacing `NAME` with the confirmed RGB camera link. `deploy` also accepts `--remote-port`, `--width`, `--height`, `--fps`, `--quality`, `--wide-angle-host`, and RealSense `--depth`/`--serial` to save boot settings. New settings take effect at the next boot or an explicit service restart. See [boot service management](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#boot-service) for migration, logs, and disabling autostart.

Inspect and activate the deployed service from the same launcher:

```bash
lite3-launcher service status ysc@192.168.1.103
lite3-launcher service logs ysc@192.168.1.103 --lines 100
lite3-launcher service restart ysc@192.168.1.103
# Optional: require the build identifier printed by deploy.
lite3-launcher service restart ysc@192.168.1.103 --expect-build sha256:YOUR_DEPLOYED_DIGEST
```

These commands support `--jump` and `--direct`, with the usual SSH/sudo prompts. Use `--remote-port` when deployment uses a port other than 8080. Restart checks systemd, port ownership and HTTP readiness, including `--backend none` deployments. It reports active legacy services and conflicting listeners for the operator to resolve. Deployment preserves the running process; restart interrupts its viewers and control sessions.

On Windows with robot Wi-Fi and a phone USB hotspot connected together, select the robot gateway explicitly if the direct route goes through the phone: `lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1`. Use the same `--jump` option for `doctor`, `deploy`, and `service`. Windows automatic route detection is not implemented.

The native RealSense/V4L2 server trusts the local network and listens on `0.0.0.0:8080` by default. Open `http://192.168.1.103:8080/` directly from any reachable LAN device, or use `view` for an SSH tunnel at `http://127.0.0.1:18080/`. All camera and control endpoints are available to clients on the trusted LAN. The local tunnel still binds to `127.0.0.1`.

Multiple clients can run `view` against the same native server and remote port. Clients reuse a control-capable listener when its environment, control mode and arm capability match the request. If no server is listening, the first client starts a detached shared server. **Ctrl+C closes that client's tunnel. The native server keeps running**, even after all clients disconnect. The default stream has a shared camera selection. The console and named SDK reads can use other sources. Options such as `--depth`, `--device`, and resolution on `view` only apply when starting a new detached server. On one computer, use different `--local-port` values for separate launcher processes, or open multiple tabs on one tunnel.

To connect to an existing service, including one managed by systemd, use `--existing-only`:

```bash
lite3-launcher view ysc@192.168.1.103 --existing-only --console
lite3-launcher view ysc@192.168.1.103 --existing-only --url-only \
  --jump ysc@192.168.2.1 --local-port 18081 --remote-port 8080
```

This mode creates only an SSH forward and checks the dev server's HTTP protocols. The service keeps its current environment, control, diagnostics and camera settings. Supply connection options; explicit server launch options such as `--backend` and `--env` are rejected. `--url-only` prints the verified URL to stdout, keeps diagnostics on stderr and leaves the tunnel running for SDK clients. Keep the terminal open until finished. Readiness checks run even with `--no-open`; the default timeout is 15 seconds, configurable with `--wait-timeout SECONDS` (1–300). An unavailable or incompatible listener produces a diagnostic and a failure exit status. See [existing-service connections](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#connect-to-an-existing-service) for details.

See [shared server lifecycle](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#shared-server-lifecycle) for stopping, restarting and updating the server. A manual foreground server can use `--bind 127.0.0.1` to listen only on loopback. Requests carrying an Origin header must still match the request's origin. ROS mode continues to use the upstream `web_video_server` and its foreground SSH lifecycle.

## HTTP endpoints

These endpoints apply to the RealSense and V4L2 servers. ROS mode uses the endpoints from `web_video_server`.

The camera endpoints below and the [control API](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#http-contract) are available without credentials to clients that can reach the server.

| Path | Response |
| --- | --- |
| `/` | Observation console. It hides a camera frame when it becomes stale. |
| `/stream.mjpg` | MJPEG stream |
| `/snapshot.jpg` | The latest valid JPEG frame |
| `/frame` | The latest RGB JPEG and paired raw depth, when available, for SDK clients |
| `/frames/<source-id>` | The latest frame for an active source, with the same binary format as `/frame` |
| `/healthz` | JSON status and frame age at the server. Returns HTTP 503 when no valid frame is available. |
| `/sources` | JSON catalog of supported detected cameras and the selected source ID. |
| `/source` | POST with JSON `{"id": "<catalog source ID>"}` to change the default viewer source. Returns the updated catalog. |
| `/capture` | POST with the same JSON to start or retry a source without changing the default. Returns the catalog. |

The `frame_age_s` field measures the time since the server captured the latest frame. It does not measure video delay from the camera to the browser.

## Development and checks

```bash
make check                 # Run syntax checks and unit tests.
make browser-test          # Optional: detect local Chrome/Chromium/Edge.
# For Linux or a different Chromium path:
make browser-test BROWSER=/usr/bin/google-chrome
```

To run the checks without Make on macOS/Linux:

```bash
python3 -B scripts/check.py --shell
python3 -B tests/console_browser_smoke.py
```

On Windows (PowerShell):

```powershell
py -3 -B scripts/check.py
py -3 -B tests/console_browser_smoke.py
# Optional explicit browser path:
py -3 -B tests/console_browser_smoke.py --browser 'C:\Program Files\Google\Chrome\Application\chrome.exe'
```

CI checks deployment, network connections, and multiple clients on Linux, macOS, and Windows. Run the core checks locally. Run the browser smoke test with an installed browser.

For SDK release checks, use a development virtual environment (Python 3.11 recommended):

```bash
python -m pip install '.[dev]'
python -B scripts/check_distribution.py
node tests/dev_client_test.js  # Node 22+ for browser client contract checks
```

The distribution check runs SDK typing checks, builds a source distribution and its wheel, and installs the tools into a clean temporary environment. It checks an external typed consumer, the console commands, deployment requests, browser assets and HTTP control against the packaged deployment bundle. Run this check locally before a release. Python 3.8 also needs `typing_extensions`; hardware extras are opt-in.

## Camera limitations

- The console shows available RealSense depth samples as a color image. The SDK exposes raw samples and the sensor's scale; measurements depend on the camera and conditions.
- The separate `native-depth` helper backend is not implemented.
- The ROS page can keep the last frame after the publisher stops. Check the ROS topic frequency to confirm that new frames arrive.

## Repository layout

```text
src/lite3/sdk/              Installable HTTP SDK, types and validation
src/lite3/protocol/         Shared wire contracts and request validation
src/lite3/server/           Server startup, control, devices and HTTP service
src/lite3/server/http/web/  Observation console and browser HTTP client
src/lite3/tools/            SSH deployment, diagnosis and viewing tools
src/lite3/tools/remote/     Remote diagnostic and startup helpers
src/lite3/bundle.py         Deployment bundle manifest and build identity
docs/                       Development API and camera usage guides
tests/                      Unit tests and the optional Chrome test
.github/                    CI, dependency updates, and contribution templates
```

Reserve `scripts/` for repository maintenance scripts. Runtime helpers belong in `src/lite3/tools/remote/`. Test fixtures belong in `tests/fixtures/` and are not deployed.

HTTP requests reach `ControlApplication`, which coordinates `ControlService` and arm gateways. `DogTransitions` owns dog motion state and uses a private control context for shared authorization, scheduling, stop handling and guarded writes. `ControlService` owns the shared dog-and-arm lease, control lock and independently scheduled UDP writer. Guarded sends can re-enter expiry and invalidate a pending generation, so transitions check each packet before writing. Posture and mode writes acquire the control lock before the feedback lock.

Serial reads reconcile capabilities with the current control state after I/O; the independently scheduled watchdog continues to own command expiry. `lite3.bundle.BUNDLE_FILES` lists the deployed modules and assets shared by `launcher.SERVER_BUNDLE` and startup build identification, with the server entry point uploaded last. The standalone arm worker keeps Python 3.6 syntax.

Setuptools installs the `lite3` package from `src/`. The SDK, server, shared protocol and deployment tools use the same source tree for installation and deployment.

The project uses the MIT license. See [LICENSE](https://github.com/zmjlucas/lite3-dev-server/blob/main/LICENSE).

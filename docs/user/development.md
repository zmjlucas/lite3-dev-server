# Develop and test

Set up a development environment on your computer and run the [local checks](#offline-tests) after you change the code. If you change the SDK or the files sent to the robot, also run the [package checks](#package-checks). For documentation changes, follow [Preview and publish](maintenance.md#preview-and-publish).

## Development environment

The SDK and the main robot service require Python 3.8 or later. You also need Git. Run the commands for your platform in the directory where you want the checkout.

=== "macOS / Linux"

    ```bash
    git clone https://github.com/zmjlucas/lite3-dev-server.git
    cd lite3-dev-server
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    ```

=== "Windows"

    ```powershell
    git clone https://github.com/zmjlucas/lite3-dev-server.git
    cd lite3-dev-server
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install -e '.[dev]'
    ```

The editable installation uses the Python files in this checkout. Run the following checks from the repository root with this environment active.

## Offline tests

=== "macOS / Linux"

    ```bash
    make check
    ```

    This runs Python and Bash syntax checks and the core tests. Use `make test` for the core tests alone.

=== "Windows"

    ```powershell
    python -B scripts/check.py
    ```

    This runs Python syntax checks and the core tests. Add `--shell` if Bash is installed and you also want the Bash syntax check.

The core test runner checks the number of tests, rejects skipped tests and enforces a five-second limit. CI runs separate deployment and connection checks on Linux, macOS and Windows. See the [CI workflow](https://github.com/zmjlucas/lite3-dev-server/blob/main/.github/workflows/ci.yml) for the commands.

## Browser tests

After changing the [console](browser-console.md), run the browser test with Chrome, Chromium or Edge installed.

=== "macOS / Linux"

    ```bash
    make browser-test
    ```

    To choose the executable, set `BROWSER`. For example, run `make browser-test BROWSER=/usr/bin/google-chrome` on a Linux computer with Chrome at that path.

=== "Windows"

    ```powershell
    python -B tests/console_browser_smoke.py
    ```

    To choose the executable, add `--browser` followed by its full path in quotes.

To check the JavaScript client against its API contract, run the following command with Node.js 22 or later.

```bash
node tests/dev_client_test.js
```

## Package checks

Use the development environment from the [setup steps](#development-environment). The check builds a wheel and source distribution, then tests an upgrade from the 0.12.0 wheel in a temporary environment.

=== "macOS / Linux"

    ```bash
    make sdk-check
    ```

=== "Windows"

    ```powershell
    python -B scripts/check_distribution.py
    ```

The check covers public types and ranges, package build information, the installed commands and the deployment bundle. If a module works in the checkout and fails after installation, inspect the [package configuration](https://github.com/zmjlucas/lite3-dev-server/blob/main/pyproject.toml) and the [deployment file list](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/bundle.py).

## Repository map

| Path | Where to make a change |
| --- | --- |
| `src/lite3/sdk/` | Python clients, actions, records, argument checks and the control CLI |
| `src/lite3/protocol/` | Request and response formats shared by the SDK and service |
| `src/lite3/server/` | HTTP handling, control ownership and device operations |
| `src/lite3/server/http/web/` | Browser console and JavaScript client |
| `src/lite3/tools/` | Deployment commands, launcher and remote helpers |
| `src/lite3/bundle.py` and `src/lite3/provenance.py` | Files in each deployment and the information used to identify a build |
| `tests/` and `scripts/` | Test cases, fixtures and commands that run the checks |
| `docs/user/` and `zensical.toml` | Published pages, navigation and site settings |

For an example that crosses several modules, see [Change a robot action](maintenance.md#change-a-robot-action).

## Robot deployment layout

The perception host runs the service under systemd. It needs Python 3.8 or later, Bash, `sudo` access for installation and permission to use the connected devices.

Each release has a directory under `/home/ysc/lite3-dev-server/releases/`. It contains `lite3/`, the `_build.json` manifest and `_lite3_dependencies.zip`. The archive supplies Rich, its dependencies and `typing_extensions`.

!!! note "Device packages on the robot"
    The host provides pySerial for the R5 arm. Camera capture uses NumPy and OpenCV. The RealSense backend also needs `pyrealsense2`. Check the `DEPENDENCIES` section of the [host report](troubleshooting.md#inspect-the-robot-host). If the service uses another Python interpreter, check that environment too.

`lite3-launcher deploy` updates the `current` link and the systemd unit to select the installed release. The running process keeps the previous code until restart. Compare the [running build](maintenance.md#build-identification) with the deployment result.

### Deployment and restart

Follow [How to install](index.md#how-to-install) to deploy the package in your environment. On macOS and Linux, `lite3-deploy` combines installation and restart. For a specific branch, run `lite3-deploy --source dev:latest` with the required branch name in place of `dev`.

A branch deployment requires Git and repository access. It updates the server only. Install the client from the same revision. The branch must include `src/lite3/tools/launcher.py` with `--result-file` support.

!!! caution "Backup retention"
    When an installation exists, `lite3-deploy` removes earlier `lite3-dev-server-backup-*.tar.gz` files before it creates a new archive. If that step fails, you can lose the previous backup. Save a separate copy first if you need it.

To diagnose a deployment failure, identify the last step that succeeded.

1. The deployer checks for idle control. It backs up the existing server directory, service unit and any systemd overrides.
2. The selected launcher installs the release. It records the build ID in the JSON file given by `--result-file`. The deployer passes that ID to `service restart` with `--expect-build`.
3. The service manager checks the installed manifest and port owner. An active service must grant a [deployment reservation](system-design.md#control-lifecycle). A stopped service can start if the port is free.
4. The manager checks that the new process owns the port and reports the expected build and [protocol versions](maintenance.md#build-identification).

If a step fails, use the [deployment troubleshooting table](troubleshooting.md#deployment-and-upgrade-problems).

## Hardware tests

Before a motion test, check the [dog's path](dog.md#before-motion) or the [arm's work area](arm.md#before-hardware-motion). Prepare an independent physical stop. Record the requested movement and its units, the SDK result and what the operator saw.

```text
Date and operator:
Robot and firmware:
SDK version and running service build:
Device and network route:
Input, units and starting conditions:
SDK result and device feedback:
Observed physical movement and stop:
Items still unverified:
```

For example, record `phase="completed"` under the SDK result. If the operator saw the elbow reach its goal and the hand was out of view, list the hand position as unverified.

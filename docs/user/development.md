# Develop and test

## Repository map

| Path | Contents |
| --- | --- |
| `src/lite3/sdk/` | Public Python SDK, managed clients, records, and validation. |
| `src/lite3/protocol/` | Shared wire contracts and request validation. |
| `src/lite3/server/` | Robot service, control, dog, arm, camera, and HTTP modules. |
| `src/lite3/server/http/web/` | Browser assets and the browser HTTP client. |
| `src/lite3/tools/` | Deployment tools and remote helpers. |
| `src/lite3/bundle.py` and `src/lite3/provenance.py` | Deployment bundle and build identification. |
| `tests/` | Unit tests, integration tests, and browser tests. |
| `scripts/` | Repository checks and package checks. |
| `docs/` | User and developer documentation. |

## Development environment

The SDK and main robot service require Python 3.8 or later. Clone the repository and make a virtual environment. A maintained Python version is recommended.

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

## Robot deployment layout

Each deployment creates a release directory under `/home/ysc/lite3-dev-server/releases/`. The `current` link selects the installed release. Each release contains the `lite3/` package, the `_build.json` manifest and the `_lite3_dependencies.zip` archive. The service loads its Python dependencies from this archive.

The systemd unit uses the selected release directory as its working directory and starts `python3 -m lite3.server` with the configured options. `lite3-launcher deploy` installs the release. The running process keeps its previous build until restart. Use [service status](troubleshooting.md#service-status) to check the running build.

### Deployment and restart

`lite3-deploy` runs installation and restart together. The default source is the installed package. For `--source BRANCH:latest`, the branch must contain `src/lite3/tools/launcher.py`. The deployer uses the selected launcher for both steps.

1. The deployer checks for idle control. If an installation exists, it saves the server directory, systemd unit and drop-ins in one backup archive.
2. The launcher installs the release and writes its `build_id` to the JSON file specified by `--result-file`. The deployer passes the ID to `service restart` with `--expect-build`.
3. The service manager checks the installed manifest and the owner of the listening port. A running service must grant a [deployment reservation](system-design.md#control-lifecycle). A stopped service can start when the port is free.
4. After activation, the manager checks that the new process owns the port and serves the expected build with the [current protocols](maintenance.md#build-identification).

!!! note "Backup retention"
    The backup step removes earlier `lite3-dev-server-backup-*.tar.gz` archives before it writes the new archive. Save a separate copy first if you need to retain one. See [Deploy on the perception host](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#deploy-on-the-perception-host).

## Offline tests

Run the syntax checks and offline test suite from the repository root:

=== "macOS / Linux"

    ```bash
    make check
    ```

    Run `make test` for the offline tests alone.

=== "Windows"

    ```powershell
    python -B scripts/check.py
    ```

    This command omits the Bash syntax check. Add `--shell` if Bash is installed and you want that check.

!!! note "Test scope"
    Offline tests use controlled device boundaries and test data. Record hardware results separately.

## Browser tests

Run the browser smoke tests with an installed Chrome, Chromium, or Edge browser:

=== "macOS / Linux"

    ```bash
    make browser-test
    ```

    To select a browser, set `BROWSER` to its executable path, for example `make browser-test BROWSER=/usr/bin/google-chrome`.

=== "Windows"

    ```powershell
    python -B tests/console_browser_smoke.py
    ```

    To select a browser, add `--browser` and the path to its executable to each command.

For the browser client contract test, use Node.js 22 or later:

```bash
node tests/dev_client_test.js
```

## Package checks

Install the development dependencies, then run:

=== "macOS / Linux"

    ```bash
    make sdk-check
    ```

=== "Windows"

    ```powershell
    python -B scripts/check_distribution.py
    ```

This check builds the wheel and source distribution. It installs the `0.12.0` wheel in a temporary environment and upgrades `lite3-dev-server` by package name. It checks SDK types, build information, installed commands and the deployment bundle. See the [development guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEVELOPMENT.md#development-and-checks) for the full check commands.

## Hardware tests

Prepare a test procedure for the robot, firmware, camera, and arm. Record the service build and the network route. Make sure a physical stop works without the service during motion tests.

Use a record with these fields:

```text
Date and operator:
Robot and firmware:
SDK and service build:
Device and connection:
Test input and conditions:
Observed result:
Unverified items:
```

Use different records for the observed feedback and the physical result. A software completion result does not show that the robot stops.

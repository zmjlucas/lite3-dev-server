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

Deployment copies the full `lite3` package to `/home/ysc/lite3-dev-server/lite3/`, with a build manifest in `/home/ysc/lite3-dev-server/_build.json`. It also copies the required Python libraries, including Rich, to `/home/ysc/lite3-dev-server/_lite3_dependencies.zip`. The service loads this archive when it starts.

The installed service uses `/home/ysc/lite3-dev-server` as its working directory and starts `python3 -m lite3.server` with its configured options. The arm worker can also run independently on an SSH host.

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

This check builds the distribution and does tests on an installed package in a temporary environment. It includes SDK type checks and installed command checks. See the [development guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEVELOPMENT.md#development-and-checks) for the full check commands.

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

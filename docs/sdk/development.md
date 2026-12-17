# Develop the SDK

Use the `dev` branch for SDK development. Install Git and uv. Select CPython 3.11 through 3.15, then run these commands in a terminal.

```bash
git clone --branch dev https://github.com/zmjlucas/lite3-studio.git
cd lite3-studio
uv sync
uv run test sdk
```

Run the remaining commands from the repository root. The SDK tests exercise the client and local files without a connected robot.

## Follow a request through the SDK

| Location | Responsibility |
| --- | --- |
| `packages/sdk/src/lite3/sdk/` | Public exports, typed records, validation, observations and device commands |
| `sdk/managed/robot.py` and `sdk/managed/session.py` under that package tree | Connection lifetime, exclusive control, cancellation and cleanup |
| `packages/sdk/src/lite3/connection/` | Profiles, OpenSSH checks, route selection and owned connections |
| `packages/sdk/src/lite3/deployment/` | Async maintenance and access to the packaged service archive |
| `packages/sdk/src/lite3/sequence/` | Local builder, file validation, execution trace and Python export |
| `packages/sdk/src/lite3/recording/` | Event logs, snapshots, indexed recordings and review |
| `packages/protocol/src/lite3/protocol/` | Shared wire contracts and verification decisions |

A user imports public types from `lite3.sdk`. `Robot` starts a connection on async entry and binds it to the caller's event loop. Read methods convert internal data to typed records. Commands require a `Control` session. Device methods also supply the local sequence builder with validated arguments.

The session holds one shared lease for dog and arm. An active motion blocks a competing submission. Independent reads and emergency stop must remain available. The private execution code handles renewal, timeouts and stop recovery. Keep blocking requests, file access, SSH and interactive prompts off the event loop.

!!! note "Keep the two cancellation paths separate"
    Cancelling an executing task must wait for cleanup and propagate cancellation. Ending only the wait preserves a pending result. Test both paths, including cleanup failure and an attempt to submit another command before reconciliation.

## Run focused checks

| Command | What it checks |
| --- | --- |
| `uv run test sdk` | Public client lifetime, cancellation, profiles, portable files and deployment code |
| `uv run test protocol` | Shared contract behavior |
| `uv run test integration` | SDK requests across component boundaries, including HTTP and local loopback sockets |
| `uv run check types` | Strict SDK type checks and accepted and rejected arm and dog literals |
| `uv run check lint` | Python lint checks |
| `uv run check docs` | The published SDK guide and its examples |

To focus on a test, pass a pytest selector, for example `uv run test sdk -k cancellation`. Keep SDK tests under `packages/sdk/tests/` independent of the robot service. Use `tests/integration/` for requests that need the service implementation.

## Check an installed package

Run `uv run build sdk` and `uv run check dist`. The package check verifies a wheel installation outside the checkout and rebuilds the source distribution. Check that SDK imports, typed examples and packaged resources work there. The client must be able to inspect and deploy the packaged service without loading its runtime modules.

The repository uses a shared release version. Service compatibility is checked per feature at connection time. Keep protocol identifiers private. When changing a wire contract, update its shared definitions and corresponding compatibility tests together.

Continue with [Contribute a change](contributing.md) for review and documentation requirements.

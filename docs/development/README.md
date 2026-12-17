# Develop Lite3 Studio

[SDK development](../sdk/development.md) · [CLI](cli.md) · [Service operations](service.md) · [R5 feedback](arm.md) · [CI and releases](releases.md)

## Tools

Start with `uv sync --locked` in the repository root. The root project installs development commands, the Python source roots and the test tools. Studio needs Node.js 24 with npm, stable Rust with Cargo, rustfmt and Clippy, and the native [Tauri prerequisites](https://v2.tauri.app/start/prerequisites/). Install OpenSSH client tools for SSH operation and connection checks.

| Host | Build requirements |
| --- | --- |
| Windows 10 22H2 or 11 x64 | Visual Studio Build Tools with Desktop development with C++, a Windows SDK and WebView2. Use PowerShell. |
| macOS 15+, Apple Silicon or Intel | Xcode Command Line Tools. Build on the processor type you distribute. |
| Ubuntu 22.04 x64 | Install `build-essential curl file libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libssl-dev libfuse2 patchelf xvfb xauth`. Use a graphical session for Studio. |

## Launch and test

Run `uv run studio`. The first run installs the locked npm dependencies and prepares the worker. The home screen starts disconnected. Use the in-app tutorial or the [operator guide](../studio/README.md) to check the workspace.

| Root command | Scope |
| --- | --- |
| `uv run test sdk` | SDK behavior and local deployment helpers |
| `uv run test studio` | Python worker, Biome, TypeScript and Vitest |
| `uv run test protocol` and `uv run test service` | Protocol behavior and service internals |
| `uv run test connection` | Native SSH and local connection lifecycle |
| `uv run test integration` | SDK calls through service endpoints, exports, recording and release logic |
| `uv run check lint`, `uv run check types` | Ruff, strict SDK types and the literal range plugin |
| `uv run check device` | Robot Python grammar and shell syntax. CI also imports the service on Python 3.8 and the standalone R5 worker on 3.6. |
| `uv run check native` | Frozen worker, Rust formatting, Clippy and Cargo tests |
| `uv run check dist` | Rebuild the sdist and exercise the wheel from an isolated installation |
| `uv run check` | Local checks and test suites. Other desktop targets and installed packages run in Actions. |

Add pytest arguments after a Python suite, for example `uv run test integration -k checkpoint -q`. The tests run without robot access. Report physical outcomes separately.

## Studio internals

The React views under `apps/studio/src` own panel layout and input. The Rust shell in `src-tauri` owns native windows and the worker process. The worker in `worker/` keeps one event loop for its SDK connection and uses request IDs for command replies. Keep slow file, SSH and camera operations off the event loop. Verify stop and shutdown while a panel is open.

Run `uv run build service` for the pinned robot archive. The SDK build stages the shared protocol and the ZIP alongside the client. `uv run build studio` freezes a native CPython 3.13 worker, checks its build and idle state, and writes the package under `apps/studio/src-tauri/target/release/bundle/`. For a prebuilt ZIP from the same commit, set `LITE3_SERVICE_ARCHIVE` to its absolute path. Release builds require a clean source commit. Ad-hoc macOS builds omit hardened runtime because the embedded framework has no Team ID. Use the same Developer ID identity for the worker and app for a signed production build.

## SDK site

Edit `docs/sdk/` and include each runnable Python file from `docs/sdk/examples/` with the snippets extension. Use Markdown links and short callouts for operating limits. Run `uv run check docs` to install the wheel, type-check the examples, build with strict warnings and inspect generated links. Preview with `uv run zensical serve -a 127.0.0.1:8000`. Change the port if necessary. The public site follows published releases. Use the matching Git tag for an older SDK.

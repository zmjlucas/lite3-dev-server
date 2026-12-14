# Maintain the project and wiki

Use the [repository map](development.md#repository-map) to locate the files for a change. For a release, [check the build identifiers](#build-identification) before you update the version numbers in the guides. For a documentation change, [preview the site](#preview-and-publish) and follow the links from the affected examples.

## Public interfaces

Use `PascalCase` for classes and type aliases, `snake_case` for functions and methods, and uppercase names for constants. Give structured inputs and results named fields in dataclasses. For example, `ArmTargets` accepts a field for each joint and `ActionResult` exposes the outcome of one action.

`VERSION` sets the SDK release. [`common.py`](https://github.com/zmjlucas/lite3-dev-server/blob/main/src/lite3/protocol/common.py) defines the control and camera protocol versions. For an incompatible change, update the SDK, service, deployment checks and browser assets together. Add migration instructions to the [SDK and command-line reference](sdk-cli.md#upgrade-to-0130).

## Change a robot action

1. Define the public input and result in `src/lite3/sdk/`. For a new angle, specify the unit, limits and behavior when the caller omits it.
2. Update the shared request checks in `src/lite3/protocol/`. Follow the [request path](system-design.md#request-path) from the HTTP handler to the device code.
3. Identify what the service needs before it can send a command. For example, a jog requires a measured starting angle to calculate the target.
4. Define how the service records delivery and verifies the result. A complete target command can miss its goal. Record that difference in the [phase and reason code](system-design.md#action-verification).
5. Update the examples and [run the checks](development.md#offline-tests). Cover strict and relaxed behavior for missing feedback, partial delivery, timeout, cancellation and cleanup failure. Check that the original reason survives cleanup and that reading the same result again keeps the warning count unchanged.

## Build identification

With the [development dependencies](development.md#development-environment) installed, run `python -m build` from the repository root. The wheel and source distribution appear in `dist/`.

To identify the **installed SDK**, run this command in the environment that runs your program.

```bash
python -c "import lite3.sdk as sdk; print(sdk.__version__); print(sdk.BUILD_INFO)"
```

To identify the **running service**, read its response headers. If you use an [SSH tunnel](index.md#set-up-an-ssh-tunnel), replace the host and port with the ones in the printed URL.

=== "macOS / Linux"

    ```bash
    curl -sS -D - -o /dev/null http://192.168.1.103:8080/api/status
    ```

=== "Windows"

    ```powershell
    curl.exe -sS -D - -o NUL http://192.168.1.103:8080/api/status
    ```

| HTTP header | Expected for this release | What it identifies |
| --- | --- | --- |
| `X-Lite3-Release` | `0.13.0` | Running service release |
| `X-Lite3-Dev-Protocol` | `13` | Control API used by the SDK and browser |
| `X-Lite3-Camera-Protocol` | `2` | Camera API used for sources and frames |
| `X-Lite3-Build` | The build ID from deployment | Exact server build that answered the request |

Compare `X-Lite3-Build` with the **server build ID from deployment**. The installed SDK has its own identifier because it covers a different set of files. See [Release and build identity](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#release-and-build-identity) for the build fields.

!!! note "Upgrading a running 0.12.0 service"
    The deployment check and reservation accept control protocols 12 and 13. After restart, the new process must report control protocol 13 and camera protocol 2. If the values differ, check [Deployment and restart](development.md#deployment-and-restart).

## Wiki files and navigation

Edit Markdown pages in `docs/user/`. Add each new page to the navigation in `zensical.toml`. Use relative Markdown links between published pages. For files elsewhere in the repository, link to the file on GitHub. For example, see [Writing the user documentation](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/WRITING_USER_DOCS.md).

## Images and text

Start a user guide with the task. Place a warning before any command that can move a device. Give the reader an observable result. For example, after a camera read, name the file the program saves and explain how to check the source ID.

Use the same name for an item throughout the site. Match Python identifiers and browser labels exactly. For language review, see the [ASD-STE100 rules and dictionary](https://www.asd-ste100.org/STE_faq.html).

Store images in `docs/user/assets/` and retain their editable sources and attribution. Give each image descriptive alternative text. For a missing illustration, add a callout that describes what the reader needs to see. Verify joint locations and directions against the robot or authoritative material before you publish an arm diagram.

## Preview and publish

The documentation tools require Python 3.11 or later. Create a separate environment from the repository root.

=== "macOS / Linux"

    ```bash
    python3 -m venv .venv-docs
    source .venv-docs/bin/activate
    python -m pip install -r requirements-docs.txt
    zensical serve
    ```

=== "Windows"

    ```powershell
    py -3 -m venv .venv-docs
    .\.venv-docs\Scripts\Activate.ps1
    python -m pip install -r requirements-docs.txt
    zensical serve
    ```

Open the URL that `zensical serve` prints. Check the platform tabs, links, diagrams and code blocks on each changed page. Press Ctrl+C to stop the preview, then build the static site.

```bash
zensical build --clean --strict
```

Verify that `site/index.html` and `site/search.json` both contain data. Open a changed page in the preview and search for one of its new headings.

The [CI workflow](https://github.com/zmjlucas/lite3-dev-server/blob/main/.github/workflows/ci.yml) publishes the site after the connection checks pass on a push to `main`. To publish from a selected branch manually, run **CI** with `deploy_docs` enabled. Set **Settings → Pages → Source** to **GitHub Actions**.

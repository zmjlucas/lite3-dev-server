# Maintain the project and wiki

## Public interfaces

SDK classes and type aliases use `PascalCase`. Functions and methods use `snake_case`; constants use uppercase names. Public structured inputs and results use dataclasses such as `ArmTargets` and `ActionResult`.

`VERSION` sets the SDK release. `src/lite3/protocol/common.py` defines the control and camera protocol versions. Update the SDK, service, deployment tools and browser assets together. See [Upgrade to 0.13.0](sdk-cli.md#upgrade-to-0130) for changes to existing programs.

## Change a robot action

Find the public action types and records in `src/lite3/sdk/`. Shared wire contracts and request checks are in `src/lite3/protocol/`. The HTTP service routes control requests through `src/lite3/server/http/server.py` and `src/lite3/server/control/application.py` to the control and device modules.

For each action, identify the inputs needed to construct the command and the evidence that confirms delivery. Define which checks verify its effect. Keep the [verification rules](system-design.md#action-verification) consistent across preflight, the device code and the managed clients.

Test both modes with missing feedback, incomplete writes, timeouts, cancellation and cleanup failures. Check that the result preserves the original reason and that repeated status reads do not repeat a warning. The [repository map](development.md#repository-map) gives the main paths.

## Build identification

Build the Python package from a checkout with the development dependencies installed:

```bash
python -m build
```

Read the installed SDK version and build information:

```bash
python -c "import lite3.sdk as sdk; print(sdk.__version__); print(sdk.BUILD_INFO)"
```

Run this command on your computer to read the service headers from the perception host.

```bash
curl -sS -D - -o /dev/null http://192.168.1.103:8080/api/status
```

Compare the response headers with the values for this checkout.

| HTTP header | Expected value | What it identifies |
| --- | --- | --- |
| `X-Lite3-Release` | `0.13.0` | The service release. |
| `X-Lite3-Dev-Protocol` | `13` | The control API used by the SDK and browser. |
| `X-Lite3-Camera-Protocol` | `2` | The camera API used for source and frame requests. |
| `X-Lite3-Build` | The build ID from deployment | The exact server build that answered the request. |

The SDK package and the deployed service have separate build identifiers. Compare the service header with the deployment result. See [Release and build identity](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#release-and-build-identity) for the fields and release steps.

!!! note "Compatibility during an upgrade"
    The deployment check and reservation accept control protocols `12` and `13`. This lets the new tools replace a running `0.12.0` service while control is idle. A new process must report both current protocols to pass the restart check. See [Deployment and restart](development.md#deployment-and-restart).

## Wiki files and navigation

The published Markdown pages are in `docs/user/`. The navigation, site URL, and theme settings are in `zensical.toml` at the repository root. Add a page to the navigation when it is ready.

Use relative Markdown links between wiki pages. For repository files outside `docs/user/`, use their GitHub URLs so the published links work. See [Writing the user documentation](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/WRITING_USER_DOCS.md).

## Images and text

Store wiki images under `docs/user/assets/`. Give each image descriptive alternative text and retain its source and provenance. Before publication, make sure that the arm joint locations and directions agree with the hardware or authoritative material.

For an image that is still needed, leave a callout with a description of the image. Write short sentences and use the same technical name for the same item. Use the project's approved terms and the [ASD-STE100 rules and dictionary](https://www.asd-ste100.org/STE_faq.html) for a full language review.

## Preview and publish

The documentation tools must have Python 3.11 or a newer version. From the repository root, install them in a documentation environment:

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

Open the URL printed by `zensical serve`. To build the static site, run:

```bash
zensical build --clean --strict
```

The output is in `site/`. The documentation workflow builds and publishes the site for pushes to `main`, or for a selected manual deployment. GitHub Pages must use **GitHub Actions** as its source.

# Writing the user documentation

The public documentation source lives in `docs/user/`. It uses Markdown and is built with Zensical. Documentation tooling requires Python 3.11 or later and is separate from the SDK's runtime requirements.

Create a documentation environment from the repository root:

```bash
python3 -m venv .venv-docs
source .venv-docs/bin/activate
python -m pip install -r requirements-docs.txt
```

On Windows PowerShell, use `py -3 -m venv .venv-docs` and `.venv-docs\Scripts\Activate.ps1` instead.

Preview the site while editing:

```bash
zensical serve
```

Build the same static site checked by CI:

```bash
zensical build --clean --strict
```

The output is written to `site/`. Navigation and the GitHub Pages URL are configured in `zensical.toml`. Add a page to `docs/user/` and update the navigation when appropriate. Link to files outside that directory with their GitHub URLs so links work on the published site.

The path above each page uses `overrides/partials/path.html`. Platform tabs use the labels `macOS / Linux` and `Windows`. Use the same labels to link the tab choices across the site.

The development pages in `docs/user/` contain the published developer guides. The separate `docs/DEVELOPMENT.md` file remains a reference for project development.

Store images alongside the user documentation, for example in `docs/user/assets/`, and refer to them with relative Markdown links. Provide descriptive alternative text and retain editable sources and image provenance. Verify physical joint positions and directions against the actual hardware or authoritative material before illustrating them.

Pushes to `main` and selected manual runs build and publish the site through GitHub Actions. Set the repository's **Settings → Pages → Source** to **GitHub Actions**.

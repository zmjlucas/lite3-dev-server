# Contribute to Lite3 Studio

Use `dev` as the base for new work. Describe the problem in [GitHub Issues](https://github.com/zmjlucas/lite3-studio/issues) or follow [private reporting](SECURITY.md) for a security problem.

## Start a checkout

Install [uv](https://docs.astral.sh/uv/) and Git. Use Python 3.13 for the development environment. The SDK supports Python 3.11–3.15.

```sh
git clone --branch dev https://github.com/zmjlucas/lite3-studio.git
cd lite3-studio
uv sync --locked
uv run test sdk
uv run lite3 --help
```

For an SDK install outside the checkout, run `uv run build sdk`. In your destination environment, run `python -m pip install dist/lite3_sdk-1.0.0-py3-none-any.whl` with the path to the wheel you built. See the [toolchain and test guide](docs/development/README.md) for Studio prerequisites and the complete checks.

## Make a change

- Check [domain terms](CONTEXT.md) and [architecture decisions](docs/adr/README.md). Keep device behavior in the SDK or service. Studio owns the user interface.
- Test observable behavior in the component that owns it. Use [integration tests](tests/integration/) for interactions between components. Keep SDK checks independent of Studio.
- Update [SDK examples](docs/sdk/examples/) and their guides with API changes. Run `uv run check docs` and review the rendered pages. Keep Studio material in the [operator guide](docs/studio/README.md) and [local development guides](docs/development/README.md).
- Get operator approval for each physical action. State the intended direction, speed and duration before a motion test. Keep device logs private and report incomplete checks.
- Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/). Submit a focused PR to `dev` with the commands and results. Squash after the required checks pass.

A release PR goes from `dev` to `main` and uses a merge commit. Follow the [release checklist](docs/development/releases.md). Keep `dev` after the merge. Use a release PR for urgent fixes too.

# Lite3 Dev Server

[![CI](https://github.com/zmjlucas/lite3-dev-server/actions/workflows/ci.yml/badge.svg)](https://github.com/zmjlucas/lite3-dev-server/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## About

lite3-dev-server provides high level API/SDK warping around hardware communications on the Lite3 robot. It unifies the control and camera interfaces into a single HTTP service.

## Quick Start

lite3-dev-server works as a Python package. It requires Python 3.8 or later. To install, create a virtual environment first:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the package (latest `main` branch):

```bash
python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
```

Use `lite3-deploy` to automatically deploy the service to a Lite3 robot:

```bash
lite3-deploy --target ysc@192.168.1.103 --jump ysc@192.168.2.1
```

After the service is deployed, you are good to go. The client connection will be opened on initializing `AsyncManagedClient('http://192.168.1.103:8080')`.

If you are using a USB connection for Hotspot Wi-fi, you should use the following command to setup a SSH tunnel. The following command directs traffic from `localhost:18080` to `192.168.1.103:8080`:

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080
```

## Documentation

Read the [user guides](https://zmjlucas.github.io/lite3-dev-server/) for simulation, arm control, and other tasks. See [writing the user documentation](docs/WRITING_USER_DOCS.md) to preview or update the site.

The project uses the MIT license. See [LICENSE](LICENSE).

![banner](docs/sdk/assets/images/lite3-dev-server-banner.png)

# Lite3 Studio

[![CI](https://github.com/zmjlucas/lite3-studio/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/zmjlucas/lite3-studio/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![SDK guide](https://img.shields.io/badge/Python-SDK_guide-blue)](https://zmjlucas.github.io/lite3-studio/)

Lite3 Studio is a desktop application and Python SDK for the DEEP Robotics Lite3 quadruped and R5 arm.

## Why?

Lite3 Studio unifies dog, arm and camera control, wrapping around their hardware interfaces. You can teach an action sequence, review the recording and export Python programs.

## Installation

**Studio.** Download the installer for your computer from [GitHub Releases](https://github.com/zmjlucas/lite3-studio/releases). See the [Studio guide](docs/studio/README.md) for installation warnings and first setup.

**Python SDK.** Use Python 3.11–3.15. Install the SDK wheel from GitHub Releases.

```sh
python -m pip install https://github.com/zmjlucas/lite3-studio/releases/download/v1.0.0/lite3_sdk-1.0.0-py3-none-any.whl
lite3 --version
```

## Documentation

Start [here](https://zmjlucas.github.io/lite3-studio/). For the development version, see the [local SDK guide](docs/sdk/index.md) and [build instructions](CONTRIBUTING.md).

## Licenses

Lite3 Studio uses the [MIT license](LICENSE). Each release lists the licenses of bundled components in `THIRD-PARTY-NOTICES.txt`.

![banner](docs/sdk/assets/images/lite3-dev-server-banner.png)

# Lite3 Studio

[![CI](https://github.com/zmjlucas/lite3-studio/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/zmjlucas/lite3-studio/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![SDK guide](https://img.shields.io/badge/Python-SDK_guide-blue)](https://zmjlucas.github.io/lite3-studio/)

Lite3 Studio is a desktop application and Python SDK for the DEEP Robotics Lite3 quadruped and R5 arm.

## Why we built it

A task such as picking up an object uses the dog, arm and cameras together. Each device has its own interface. Studio brings their feedback into one workspace. You can teach a sequence there, review the recording and export a Python program. Scripts and Studio use the same robot service and control limits.

## Install

**Studio.** Download the installer for your computer from [GitHub Releases](https://github.com/zmjlucas/lite3-studio/releases). Choose Windows 10 22H2 or 11 x64, macOS 15 or later on Apple Silicon or Intel, or Linux x64. See the [Studio guide](docs/studio/README.md) for installation warnings and first setup.

**Python SDK.** Use Python 3.11–3.15. Once the 1.0.0 release is available, install its wheel in your Python environment.

```sh
python -m pip install https://github.com/zmjlucas/lite3-studio/releases/download/v1.0.0/lite3_sdk-1.0.0-py3-none-any.whl
lite3 --version
```

Start with [read-only status](https://zmjlucas.github.io/lite3-studio/). For the development version, see the [local SDK guide](docs/sdk/index.md) and [build instructions](CONTRIBUTING.md).

Keep the robot on a [trusted private network](SECURITY.md). Installing a client leaves the robot unchanged.

## Licenses

Lite3 Studio uses the [MIT license](LICENSE). Each release lists the licenses of bundled components in `THIRD-PARTY-NOTICES.txt`.

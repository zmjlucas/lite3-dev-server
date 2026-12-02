# Quick Start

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

The deployment uses the `main` branch by default. Add `--branch BRANCH` to select another upstream branch.

If you are using a USB connection for Hotspot Wi-fi, you should setup a SSH tunnel. The following command directs traffic between `localhost:18080` and `192.168.1.103:8080`:

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080
```

# Try the local simulator

The simulator gives you a control console and simulated robot state on your computer. You can use it without a robot or camera.

## Install the tools

You need Python 3.8 or later and Git. Create a virtual environment and install the package from the project's `main` branch:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
```

On Windows PowerShell, use `py -3 -m venv .venv` and `.venv\Scripts\Activate.ps1` for the first two commands.

## Open the control console

Start the simulator:

```bash
lite3-sim --port 8080
```

Open [http://127.0.0.1:8080/control](http://127.0.0.1:8080/control). The console shows simulated control and arm state. Keep the terminal running while you use it, and press **Ctrl+C** there when you are finished.

If port 8080 is in use, run `lite3-sim --port 0` and open the URL printed in the terminal, followed by `/control`.

## Try an arm movement

Follow [Get to know the arm](arm.md) to move a simulated joint using Python. That example starts a separate temporary simulator. The camera preview has no image in this simulation.

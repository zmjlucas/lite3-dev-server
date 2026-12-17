#!/usr/bin/env python3
"""Start Lite3 Studio for development. Pass extra arguments to `tauri dev`.

Run `make studio` or `python3 scripts/run_desktop.py`. Install Node.js with npm
and a stable Rust toolchain first. The first run prepares the Python environment,
installs the locked frontend dependencies and builds the app.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / 'apps/desktop'
VENV = ROOT / '.venv'


def needs_install(marker, *inputs):
    if not marker.is_file():
        return True
    installed = marker.stat().st_mtime_ns
    return any(path.stat().st_mtime_ns > installed for path in inputs)


def has_tools(*names, path=None):
    return all(shutil.which(name, path=path) for name in names)


def main():
    if sys.argv[1:] in (['-h'], ['--help']):
        print(__doc__)
        return 0

    os.chdir(ROOT)
    npm = shutil.which('npm')
    if not npm or not shutil.which('node'):
        sys.exit('Install Node.js with npm to start Lite3 Studio.')

    python = VENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    paths = [str(python.parent), *os.get_exec_path()]

    # Use this checkout's Rust tools, then PATH, then another worktree's tools.
    roots = [ROOT]
    if not has_tools('cargo', 'rustc') and (ROOT / '.git').exists() and shutil.which('git'):
        trees = subprocess.check_output(['git', 'worktree', 'list', '--porcelain', '-z'], text=True)
        roots.extend(Path(entry.split(' ', 1)[1]) for entry in trees.split('\0') if entry.startswith('worktree '))
    for root in roots:
        runtime = root / '.runtime'
        bins = (runtime / 'rustup/toolchains').glob('stable-*/bin')
        toolchain = next((p for p in bins if has_tools('cargo', 'rustc', path=str(p))), None)
        if toolchain:
            paths.insert(0, str(toolchain))
            os.environ.setdefault('RUSTUP_HOME', str(runtime / 'rustup'))
            os.environ.setdefault('CARGO_HOME', str(runtime / 'studio-cargo'))
            break
    os.environ['PATH'] = os.pathsep.join(paths)
    if not has_tools('cargo', 'rustc'):
        sys.exit('Install stable Rust with Cargo to start Lite3 Studio.')

    if not python.is_file():
        subprocess.run([sys.executable, '-m', 'venv', VENV], check=True)
    marker = VENV / '.studio-dependencies'
    if (needs_install(marker, ROOT / 'pyproject.toml', ROOT / 'setup.py', ROOT / 'VERSION')
            or not has_tools('pyinstaller', path=str(python.parent))):
        if not has_tools('pip', path=str(python.parent)):
            subprocess.run([python, '-m', 'ensurepip', '--default-pip'], check=True)
        subprocess.run([python, '-m', 'pip', 'install', '-e', '.[desktop]'], check=True)
        marker.touch()

    os.chdir(DESKTOP)
    modules = DESKTOP / 'node_modules'
    if (needs_install(modules / '.package-lock.json', DESKTOP / 'package.json', DESKTOP / 'package-lock.json')
            or not has_tools('tauri', 'vite', path=str(modules / '.bin'))):
        subprocess.run([npm, 'ci', '--include=dev', '--no-audit', '--no-fund'], check=True)

    # Tauri builds the worker if missing, starts Vite and compiles Rust incrementally.
    return subprocess.call([npm, 'run', 'tauri', '--', 'dev', *sys.argv[1:]])


if __name__ == '__main__':
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except KeyboardInterrupt:
        sys.exit(130)

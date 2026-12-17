"""Developer commands for the Lite3 Studio workspace."""
import argparse
import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .build.packages import ROOT, VERSION, build_sdk, service


STUDIO = ROOT / 'apps/studio'
SUITES = {'sdk': 'packages/sdk/tests', 'protocol': 'packages/protocol/tests',
          'service': 'services/robot/tests', 'integration': 'tests/integration',
          'studio': 'apps/studio/tests', 'connection': 'tests/connection'}
CHECKS = ('lint', 'types', 'device', 'docs', 'dist', 'native')


def run(*args: object, cwd: Path = ROOT) -> None:
    code = subprocess.call([str(arg) for arg in args], cwd=cwd)
    if code:
        raise SystemExit(code)


def rust_tools() -> None:
    runtime = ROOT / '.runtime'
    if not shutil.which('cargo'):
        local = next((runtime / 'rustup/toolchains').glob('stable-*/bin'), None)
        if local:
            os.environ['PATH'] = str(local) + os.pathsep + os.environ['PATH']
            os.environ.setdefault('RUSTUP_HOME', str(runtime / 'rustup'))
            os.environ.setdefault('CARGO_HOME', str(runtime / 'studio-cargo'))
    if not shutil.which('cargo'):
        raise SystemExit('Install the stable Rust toolchain.')


def desktop_tools() -> str:
    rust_tools()
    npm = shutil.which('npm')
    if not npm:
        raise SystemExit('Install Node.js with npm.')
    marker = STUDIO / 'node_modules/.package-lock.json'
    if not marker.exists() or any((STUDIO / file).stat().st_mtime_ns > marker.stat().st_mtime_ns
                                  for file in ('package-lock.json', 'package.json')):
        run(npm, 'ci', '--include=dev', '--no-audit', '--no-fund', cwd=STUDIO)
    return npm


def studio() -> None:
    run(desktop_tools(), 'run', 'tauri', '--', 'dev', *sys.argv[1:], cwd=STUDIO)


def build() -> None:
    parser = argparse.ArgumentParser(description='Build a Lite3 Studio distribution.')
    parser.add_argument('target', choices=('sdk', 'service', 'studio'))
    args = parser.parse_args()
    if args.target == 'service':
        print(service(rebuild=True))
    elif args.target == 'sdk':
        build_sdk()
    else:
        import json
        import tomllib
        package = json.loads((STUDIO / 'package.json').read_text())
        crate = tomllib.loads((STUDIO / 'src-tauri/Cargo.toml').read_text())
        if package['version'] != VERSION or crate['package']['version'] != VERSION:
            raise SystemExit('Refresh the Studio version files from VERSION before building.')
        os.environ['LITE3_SERVICE_ARCHIVE'] = str(service())
        extra = []
        if sys.platform == 'darwin' and os.environ.get('APPLE_SIGNING_IDENTITY', '-') == '-':
            # Ad-hoc signatures have no Team ID. Library validation rejects the
            # embedded Python framework after Tauri re-signs the one-file worker.
            extra = ['--config', json.dumps({'bundle': {'macOS': {
                'signingIdentity': '-', 'hardenedRuntime': False}}})]
        run(desktop_tools(), 'run', 'tauri', '--', 'build', *extra, cwd=STUDIO)


def test() -> None:
    parser = argparse.ArgumentParser(description='Run one component suite or the complete test set.')
    parser.add_argument('suite', choices=[*SUITES, 'all'], nargs='?', default='all')
    args, extra = parser.parse_known_args()
    if args.suite != 'connection':
        selection = [] if args.suite == 'all' else [SUITES[args.suite]]
        run(sys.executable, '-m', 'pytest', *selection, *extra)
    if args.suite in ('studio', 'all'):
        run(desktop_tools(), 'run', 'check', cwd=STUDIO)
    if args.suite in ('connection', 'all'):
        run(sys.executable, 'scripts/test_connections.py')


def check() -> None:
    parser = argparse.ArgumentParser(description='Run all local checks or one named check.')
    parser.add_argument('target', choices=[*CHECKS, 'all'], default='all', nargs='?')
    choice = parser.parse_args().target
    if choice == 'all':
        for target in CHECKS:
            run(Path(sys.executable).with_name('check.exe' if os.name == 'nt' else 'check'), target)
        run(Path(sys.executable).with_name('test.exe' if os.name == 'nt' else 'test'))
    elif choice == 'lint':
        run(sys.executable, '-m', 'ruff', 'check', 'packages', 'services', 'apps/studio/worker', 'tests', 'scripts')
    elif choice == 'types':
        run(sys.executable, '-m', 'mypy', '--strict', 'packages/sdk/src/lite3/sdk',
            'packages/sdk/src/lite3/cli', 'packages/sdk/src/lite3/deployment/async_service.py')
        for device in ('arm', 'dog'):
            run(sys.executable, f'scripts/check_{device}_range_types.py')
    elif choice == 'device':
        for folder in ('services/robot/src', 'packages/protocol/src', 'packages/sdk/src/lite3/deployment/remote_helpers'):
            for file in (ROOT / folder).rglob('*.py'):
                grammar = (3, 6) if file.name == 'worker.py' else (3, 8)
                ast.parse(file.read_text(encoding='utf-8'), filename=str(file), feature_version=grammar)
        if shutil.which('bash') and os.name != 'nt':
            for file in (ROOT / 'packages/sdk/src/lite3/deployment/remote_helpers').glob('*.sh'):
                run('bash', '-n', file)
    elif choice == 'native':
        rust_tools()
        run(sys.executable, 'scripts/build_desktop.py')
        for command in (['fmt', '--all', '--check'], ['clippy', '--locked', '--workspace', '--all-targets', '--', '-D', 'warnings'],
                        ['test', '--locked', '--workspace']):
            run('cargo', *command, cwd=STUDIO / 'src-tauri')
    elif choice == 'docs':
        run(sys.executable, '-m', 'scripts.check.docs')
    else:
        run(sys.executable, 'scripts/check_distribution.py')

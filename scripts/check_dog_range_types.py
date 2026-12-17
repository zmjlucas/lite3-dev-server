"""Verify the optional mypy plugin against valid and invalid dog speed calls."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests' / 'fixtures' / 'dog_range_typecheck.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed-python', help='check an installed SDK in this Python environment')
    arguments = parser.parse_args()
    expected = {number: line.split('# range-error', 1)[1].strip()
                for number, line in enumerate(FIXTURE.read_text(encoding='utf-8').splitlines(), 1)
                if '# range-error' in line}
    booleans = {number for number, line in enumerate(FIXTURE.read_text(encoding='utf-8').splitlines(), 1)
                if '# bool-error' in line}
    with tempfile.TemporaryDirectory(prefix='lite3-dog-mypy-') as directory:
        config = Path(directory) / 'mypy.ini'
        config.write_text('[mypy]\npython_version = 3.11\nstrict = True\n'
                          'plugins = lite3.sdk.mypy_plugin\n', encoding='utf-8')
        environment = dict(os.environ)
        environment.pop('MYPYPATH', None)
        command = [sys.executable, '-m', 'mypy', '--config-file', str(config), '--no-incremental']
        if arguments.installed_python:
            package_path = subprocess.check_output([arguments.installed_python, '-I', '-c',
                'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip()
            environment['PYTHONPATH'] = package_path
            command.extend(('--python-executable', arguments.installed_python))
            working_directory = Path.cwd()
        else:
            environment['PYTHONPATH'] = os.pathsep.join(str(ROOT / 'packages' / name / 'src') for name in ('sdk', 'protocol'))
            environment['MYPYPATH'] = environment['PYTHONPATH']
            working_directory = ROOT
        command.append(str(FIXTURE))
        result = subprocess.run(command, cwd=str(working_directory),
                                env=environment, text=True, capture_output=True)
    errors = [line for line in result.stdout.splitlines() if ': error:' in line]
    for number, unit in expected.items():
        if not any(':{}: error:'.format(number) in line and 'outside the permitted range' in line
                   and (not unit or ' in {}'.format(unit) in line) for line in errors):
            raise AssertionError('Missing expected type error on line {}:\n{}{}'.format(
                number, result.stdout, result.stderr))
    for number in booleans:
        if not any(':{}: error:'.format(number) in line and 'boolean' in line for line in errors):
            raise AssertionError('Missing expected boolean error on line {}:\n{}{}'.format(
                number, result.stdout, result.stderr))
    if result.returncode != 1 or len(errors) != len(expected) + len(booleans):
        raise AssertionError('Unexpected mypy result:\n{}{}'.format(result.stdout, result.stderr))
    print('PASS: mypy rejected {} invalid dog speed inputs and accepted valid inputs'.format(
        len(expected) + len(booleans)))


if __name__ == '__main__':
    main()

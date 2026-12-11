"""Deploy the Lite3 development server over SSH."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from rich.text import Text

from lite3._logging import rich_console
from lite3.tools._deploy_output import (LOG, configure_deploy_logging, log_command,
                                        run_with_logged_stderr, stream_launcher)


REMOTE_HELPER = Path(__file__).resolve().parent / 'remote' / 'deploy_helper.py'
DEFAULT_REPOSITORY = 'https://github.com/zmjlucas/lite3-dev-server.git'
TRACE_SETUP = r'''
import logging
import os
import sys
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

def quote_arg(part):
    value = os.fsdecode(part)
    if '\n' in value or '\r' in value or '\t' in value:
        escaped = value.replace('\\', '\\\\').replace("'", "\\'")
        escaped = escaped.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
        return "$'" + escaped + "'"
    return shlex.quote(value)

class TraceConsole(Console):
    def on_broken_pipe(self):
        self.quiet = True

class TraceHandler(RichHandler):
    def render(self, *, record, traceback, message_renderable):
        result = super().render(record=record, traceback=traceback, message_renderable=message_renderable)
        if isinstance(result, Table):
            result.expand = False
        return result

console = TraceConsole(stderr=True, force_jupyter=False, width=1000000, height=25,
                       force_terminal=False if os.environ.get('NO_COLOR') or
                       os.environ.get('TERM') == 'dumb' else None)
handler = TraceHandler(console=console, show_path=False, omit_repeated_times=False, log_time_format='%H:%M:%S')
handler.setFormatter(logging.Formatter('%(name)s: %(message)s'))
trace_log = logging.getLogger('lite3.deploy.command')
trace_log.setLevel(logging.DEBUG)
trace_log.propagate = False
trace_log.handlers = [handler]
'''
SSH_WRAPPER = '''\
#!/usr/bin/env python3
import shlex
''' + TRACE_SETUP + '''\
name = os.path.basename(sys.argv[0]).upper()
binary = os.environ['LITE3_DEPLOY_' + name + '_BIN']
options = ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=60',
           '-o', 'ControlPath=' + os.environ['LITE3_DEPLOY_CONTROL_PATH']]
command = [binary] + options + sys.argv[1:]
if os.environ.get('LITE3_DEPLOY_VERBOSE') == '1':
    trace_log.debug('[command] %s', ' '.join(quote_arg(part) for part in command))
os.execv(binary, command)
'''
LAUNCHER_TRACER = '''\
import runpy
import shlex
import subprocess
''' + TRACE_SETUP + '''\
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))

class TracedPopen(subprocess.Popen):
    def __init__(self, args, *popen_args, **kwargs):
        if isinstance(args, (str, bytes, os.PathLike)):
            text = quote_arg(args)
        else:
            text = ' '.join(quote_arg(part) for part in args)
        trace_log.debug('[command] %s', text)
        super().__init__(args, *popen_args, **kwargs)

subprocess.Popen = TracedPopen
runpy.run_path(sys.argv[0], run_name='__main__')
'''
def remote_action(target, route, action, helper, env):
    result = run_with_logged_stderr(['ssh'] + route + [target, 'python3 - ' + action], input=helper,
                                    stdout=subprocess.PIPE, text=True, env=env, check=True)
    return result.stdout.strip()


def deploy(args):
    repository = os.environ.get('LITE3_DEV_SERVER_REPOSITORY') or DEFAULT_REPOSITORY
    launcher_route = ['--jump', args.jump] if args.jump else ['--direct']
    ssh_route = ['-o', 'ConnectTimeout=30'] + (['-J', args.jump] if args.jump else [])
    ssh = shutil.which('ssh')
    scp = shutil.which('scp')
    git = None if args.offline else shutil.which('git')
    helper = REMOTE_HELPER.read_text(encoding='utf-8')
    code = 1
    temporary_root = '/tmp' if os.name != 'nt' and Path('/tmp').is_dir() else None
    with tempfile.TemporaryDirectory(prefix='lite3-deploy-', dir=temporary_root) as directory:
        work = Path(directory)
        control_path = str(work / 'ssh-%C')
        env = os.environ.copy()
        try:
            if not ssh or not scp:
                raise FileNotFoundError('Install OpenSSH: both ssh and scp are required.')
            if not args.offline and not git:
                raise FileNotFoundError('Install Git to fetch the deployment source, or add --offline '
                                        'to deploy the installed package.')
            wrappers = work / 'bin'
            wrappers.mkdir()
            for name in ('ssh', 'scp'):
                wrapper = wrappers / name
                wrapper.write_text(SSH_WRAPPER.replace('#!/usr/bin/env python3', '#!' + sys.executable, 1),
                                   encoding='utf-8')
                wrapper.chmod(0o755)
            tracer = work / 'trace_launcher.py'
            tracer.write_text(LAUNCHER_TRACER, encoding='utf-8')
            env.update(PATH=str(wrappers) + os.pathsep + env.get('PATH', ''),
                       LITE3_DEPLOY_SSH_BIN=ssh, LITE3_DEPLOY_SCP_BIN=scp,
                       LITE3_DEPLOY_CONTROL_PATH=control_path,
                       LITE3_DEPLOY_TRACER=str(tracer),
                       LITE3_DEPLOY_VERBOSE='1' if args.verbose else '0')

            if args.offline:
                launcher_path = Path(__file__).resolve().parent / 'launcher.py'
                source_path = str(launcher_path.parents[2])
                LOG.info('Using the installed package at %s.', launcher_path.parents[1])
                if args.branch is not None:
                    LOG.warning('The --branch option is ignored with --offline; '
                                'the installed package is deployed.')
            else:
                branch = args.branch if args.branch is not None else 'main'
                source = work / 'source'
                LOG.info('Cloning %s@%s...', repository, branch)
                clone = [git, 'clone', '--quiet', '--depth', '1', '--branch', branch,
                         '--', repository, str(source)]
                log_command(clone, args.verbose)
                try:
                    run_with_logged_stderr(clone, env=env, check=True)
                except subprocess.CalledProcessError:
                    LOG.warning('If the repository is unreachable, add --offline to deploy '
                                'the installed package.')
                    raise
                rev_parse = [git, '-C', str(source), 'rev-parse', 'HEAD']
                log_command(rev_parse, args.verbose)
                revision = run_with_logged_stderr(rev_parse, stdout=subprocess.PIPE,
                                                  text=True, env=env, check=True).stdout.strip()
                LOG.info('Upstream revision: %s', revision[:6])
                source_path = str(source / 'src')
                launcher_path = source / 'src' / 'lite3' / 'tools' / 'launcher.py'
                if not launcher_path.is_file():
                    launcher_path = source / 'src' / 'launcher.py'
            env['PYTHONPATH'] = source_path + os.pathsep + env.get('PYTHONPATH', '')
            launcher = [sys.executable, '-B', str(launcher_path)]
            upload = (launcher + ['deploy', args.target] + launcher_route +
                      ['--backend', 'realsense', '--wide-angle-host', '192.168.1.120',
                       '--env', 'dist', '--control-mode', 'hardware', '--dog-host', '192.168.1.120',
                       '--dog-state-port', '43897', '--dog-state-interface', 'eth0'])
            restart = launcher + ['service', 'restart', args.target] + launcher_route

            LOG.info('Connecting to %s%s.', args.target,
                     ' through ' + args.jump if args.jump else ' directly')
            LOG.info('Checking robot control before deployment...')
            idle = remote_action(args.target, ssh_route, 'idle', helper, env)
            LOG.info('%s', idle, extra={'rich_style': 'green' if idle == 'Robot control is idle.' else None})
            LOG.info('Saving the previous deployment...')
            backup = json.loads(remote_action(args.target, ssh_route, 'backup', helper, env))
            if backup:
                size = float(backup['size'])
                for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
                    if size < 1000 or unit == 'TB':
                        break
                    size /= 1000
                display = '{} B'.format(int(size)) if unit == 'B' else '{:.1f} {}'.format(size, unit)
                LOG.info('Previous deployment saved to %s (%s).', backup['path'], display)
            else:
                LOG.info('No previous deployment was found.')

            LOG.info('Uploading files and installing the service...')
            build = stream_launcher(upload, env, args.verbose)
            if not build:
                raise RuntimeError('Could not identify the deployed build; the service was not restarted.')
            LOG.info('Checking robot control before restart...')
            idle = remote_action(args.target, ssh_route, 'idle', helper, env)
            LOG.info('%s', idle, extra={'rich_style': 'green' if idle == 'Robot control is idle.' else None})
            legacy = run_with_logged_stderr(['ssh'] + ssh_route + [args.target,
                                            'systemctl show --property=ActiveState --value '
                                            'lite3-camera-server.service 2>/dev/null || true'],
                                            stdout=subprocess.PIPE, text=True, env=env, check=True).stdout.strip()
            if legacy in ('active', 'activating', 'deactivating', 'reloading'):
                LOG.warning('Stopping the legacy camera service before starting the dev-server.')
                stream_launcher(['ssh', '-tt'] + ssh_route + [args.target,
                                'sudo -v && sudo -n systemctl stop lite3-camera-server.service'], env)
            elif legacy not in ('inactive', 'failed'):
                raise RuntimeError('Cannot determine the legacy camera service state: ' + legacy)
            LOG.info('Restarting the service and checking build %s...', build)
            stream_launcher(restart + ['--expect-build', build], env, args.verbose)
            code = 0
        except subprocess.CalledProcessError as error:
            code = error.returncode if error.returncode > 0 else 128 - error.returncode
            LOG.error('A deployment step failed (exit %s).', code)
        except (OSError, RuntimeError, ValueError) as error:
            LOG.error('%s', error)
        except KeyboardInterrupt:
            code = 130
            LOG.warning('Deployment interrupted.')
        finally:
            running = 'unknown'
            if ssh:
                control = [ssh, '-o', 'ControlPath=' + control_path] + ssh_route
                try:
                    check = control + ['-O', 'check', args.target]
                    log_command(check, args.verbose)
                    checked = subprocess.run(check,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    if checked.returncode == 0:
                        commit = control + ['-o', 'ControlMaster=no', '-o', 'BatchMode=yes',
                                            '-o', 'ConnectTimeout=5', args.target, 'python3 - commit']
                        log_command(commit, args.verbose)
                        result = subprocess.run(commit,
                                                input=helper, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                text=True, timeout=7)
                        if result.returncode == 0 and re.fullmatch(r'[0-9a-f]{6}', result.stdout.strip()):
                            running = result.stdout.strip()
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if code == 0:
                LOG.info('✔ Deployment succeeded.', extra={'rich_style': 'green'})
            else:
                LOG.error('❌ Deployment failed (exit %s).', code)
            if code == 0 and running == 'unknown':
                LOG.warning('The running dev-server commit could not be verified.')
            LOG.info('Running dev-server commit: %s', running)
            tunnel = ['lite3-launcher', 'view', args.target] + launcher_route + [
                '--existing-only', '--url-only', '--local-port', '18080']
            LOG.info('If you are using a USB connection for Hotspot Wi-fi, use the following command '
                     'to open a SSH tunnel:')
            rich_console(sys.stdout).print(Text(' '.join(shlex.quote(part) for part in tunnel), style='green'),
                                           soft_wrap=True)
            if ssh:
                try:
                    close = [ssh, '-o', 'ControlPath=' + control_path] + ssh_route + ['-O', 'exit', args.target]
                    log_command(close, args.verbose)
                    subprocess.run(close, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'Default target: ysc@192.168.1.103; jump host: ysc@192.168.2.1. '
        'SSH and sudo can ask for passwords.'))
    parser.add_argument('--target', default='ysc@192.168.1.103', help='perception host SSH target')
    parser.add_argument('--jump', default='ysc@192.168.2.1', help='SSH jump host')
    parser.add_argument('--branch', help='upstream Git branch to deploy (default: main)')
    parser.add_argument('--offline', action='store_true',
                        help='deploy files from the installed package; ignore --branch')
    parser.add_argument('--direct', dest='jump', action='store_const', const=None,
                        help='connect without a jump host')
    parser.add_argument('--verbose', action='store_true', help='show executed commands')
    args = parser.parse_args(argv)

    configure_deploy_logging()
    return deploy(args)


if __name__ == '__main__':
    sys.exit(main())

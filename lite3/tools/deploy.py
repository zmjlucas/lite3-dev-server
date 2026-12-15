"""Deploy the Lite3 development server over SSH."""
import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

from rich.text import Text

from lite3._compatibility import ReleaseVersions, local_release, parse_release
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
import shlex
''' + TRACE_SETUP + '''\
name = sys.argv.pop(1).upper()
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


def source_branch(value):
    """Return the requested branch, or None to deploy the installed package."""
    if value == 'local':
        return None
    branch, _, revision = value.partition(':')
    if not branch or branch.startswith('-') or revision != 'latest':
        raise argparse.ArgumentTypeError('use local or BRANCH:latest, for example dev:latest')
    return branch


def report_update(repository, installed, main_checkout=None):
    """Compare the installed client with main, independently of the deployment source."""
    try:
        if not installed:
            return
        if main_checkout is not None:
            upstream = (main_checkout / 'VERSION').read_text(encoding='utf-8').strip()
        else:
            github = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?', repository)
            if not github:
                return
            url = 'https://api.github.com/repos/{}/contents/VERSION?ref=main'.format(github[1])
            request = Request(url, headers={'Accept': 'application/vnd.github.raw+json'})
            with urlopen(request, timeout=2) as response:
                upstream = response.read(64).decode('ascii').strip()
        if not parse_release(upstream):
            return
        if tuple(map(int, upstream.split('.'))) > tuple(map(int, installed.split('.'))):
            LOG.info('Lite3 %s is available on main. The installed client is %s.', upstream, installed)
    except (OSError, HTTPException, ValueError):
        # The robot network can have no route to GitHub.
        return


def remote_action(target, route, action, helper, env):
    result = run_with_logged_stderr(['ssh'] + route + [target, 'python3 - ' + action], input=helper,
                                    stdout=subprocess.PIPE, text=True, env=env, check=True)
    return result.stdout.strip()


def deploy(args):
    client_release = local_release()
    repository = os.environ.get('LITE3_DEV_SERVER_REPOSITORY') or DEFAULT_REPOSITORY
    launcher_route = ['--jump', args.jump] if args.jump else ['--direct']
    ssh_route = ['-o', 'ConnectTimeout=30'] + (['-J', args.jump] if args.jump else [])
    ssh = shutil.which('ssh')
    scp = shutil.which('scp')
    branch = args.branch
    git = shutil.which('git') if branch else None
    helper = REMOTE_HELPER.read_text(encoding='utf-8')
    manager = REMOTE_HELPER.with_name('manage_service.py').read_text(encoding='utf-8')
    code = 1
    temporary_root = '/tmp' if os.name != 'nt' and Path('/tmp').is_dir() else None
    with tempfile.TemporaryDirectory(prefix='lite3-deploy-', dir=temporary_root) as directory:
        work = Path(directory)
        control_path = str(work / 'ssh-%C')
        env = os.environ.copy()
        try:
            if not ssh or not scp:
                raise FileNotFoundError('Install OpenSSH: both ssh and scp are required.')
            if branch and not git:
                raise FileNotFoundError('Install Git to fetch the deployment source, or use --source local '
                                        'to deploy the installed package.')
            wrappers = work / 'bin'
            wrappers.mkdir()
            helper_path = work / 'ssh_wrapper.py'
            helper_path.write_text(SSH_WRAPPER, encoding='utf-8')
            for name in ('ssh', 'scp'):
                wrapper = wrappers / name
                # A shebang cannot quote a Python path that contains spaces.
                command = shlex.join([sys.executable, str(helper_path), name])
                wrapper.write_text('#!/bin/sh\nexec ' + command + ' "$@"\n', encoding='utf-8')
                wrapper.chmod(0o755)
            tracer = work / 'trace_launcher.py'
            tracer.write_text(LAUNCHER_TRACER, encoding='utf-8')
            env.update(PATH=str(wrappers) + os.pathsep + env.get('PATH', ''),
                       LITE3_DEPLOY_SSH_BIN=ssh, LITE3_DEPLOY_SCP_BIN=scp,
                       LITE3_DEPLOY_CONTROL_PATH=control_path,
                       LITE3_DEPLOY_TRACER=str(tracer),
                       LITE3_DEPLOY_VERBOSE='1' if args.verbose else '0')

            source = work / 'source'
            if branch is None:
                launcher_path = Path(__file__).resolve().parent / 'launcher.py'
                source_path = str(launcher_path.parents[2])
                LOG.info('Using the installed package at %s.', launcher_path.parents[1])
            else:
                LOG.info('Cloning %s@%s...', repository, branch)
                clone = [git, 'clone', '--quiet', '--depth', '1', '--branch', branch,
                         '--', repository, str(source)]
                log_command(clone, args.verbose)
                try:
                    run_with_logged_stderr(clone, env=env, check=True)
                except subprocess.CalledProcessError:
                    LOG.warning('If the repository is unreachable, use --source local to deploy '
                                'the installed package.')
                    raise
                # Git clone --branch also accepts tags. Require a local branch head.
                rev_parse = [git, '-C', str(source), 'rev-parse', '--verify', 'refs/heads/' + branch]
                log_command(rev_parse, args.verbose)
                try:
                    revision = run_with_logged_stderr(rev_parse, stdout=subprocess.PIPE,
                                                      text=True, env=env, check=True).stdout.strip()
                except subprocess.CalledProcessError as error:
                    raise RuntimeError('Cannot verify the upstream branch {}.'.format(branch)) from error
                LOG.info('Upstream revision: %s', revision[:6])
                for package_root in (source, source / 'src'):
                    launcher_path = package_root / 'lite3' / 'tools' / 'launcher.py'
                    if launcher_path.is_file():
                        source_path = str(package_root)
                        break
                else:
                    raise RuntimeError('The selected branch does not contain a packaged Lite3 launcher.')
            report_update(repository, client_release, source if branch == 'main' else None)
            env['PYTHONPATH'] = source_path + os.pathsep + env.get('PYTHONPATH', '')
            launcher = [sys.executable, '-B', str(launcher_path)]
            result_file = work / 'deployment.json'
            upload = (launcher + ['deploy', args.target, '--result-file', str(result_file)] + launcher_route +
                      ['--backend', 'realsense', '--wide-angle-host', '192.168.1.120',
                       '--env', 'dist', '--control-mode', 'hardware', '--dog-host', '192.168.1.120',
                       '--dog-state-port', '43897', '--dog-state-interface', 'eth0'])
            restart = launcher + ['service', 'restart', args.target] + launcher_route

            LOG.info('Connecting to %s%s.', args.target,
                     ' through ' + args.jump if args.jump else ' directly')
            LOG.info('Checking robot control before deployment...')
            idle = remote_action(args.target, ssh_route, 'idle', manager, env)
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
            stream_launcher(upload, env, args.verbose)
            try:
                result = json.loads(result_file.read_text(encoding='utf-8'))
            except (OSError, ValueError) as error:
                raise RuntimeError('Cannot read the deployment result. Check the launcher version.') from error
            build = result.get('build_id') if isinstance(result, dict) else None
            if not isinstance(build, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', build):
                raise RuntimeError('Invalid deployment result. The service was not restarted.')
            LOG.info('Checking robot control before restart...')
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
            server_release = None
            if ssh:
                control = [ssh, '-o', 'ControlPath=' + control_path] + ssh_route
                try:
                    check = control + ['-O', 'check', args.target]
                    log_command(check, args.verbose)
                    subprocess.run(check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=5, check=True)
                    probe = control + ['-o', 'ControlMaster=no', '-o', 'BatchMode=yes',
                                       '-o', 'ConnectTimeout=5', args.target, 'python3 - identity']
                    log_command(probe, args.verbose)
                    result = subprocess.run(probe, input=helper, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                            text=True, timeout=7, check=True)
                    identity = json.loads(result.stdout)
                    if isinstance(identity, dict):
                        server_release = parse_release(identity.get('release'))
                        commit = identity.get('commit')
                        if isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit):
                            running = commit[:6]
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
            if code == 0:
                LOG.info('✔ Deployment succeeded.', extra={'rich_style': 'green'})
            else:
                LOG.error('❌ Deployment failed (exit %s).', code)
            LOG.info('%s', ReleaseVersions(client_release, server_release))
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
    parser.add_argument('--source', dest='branch', metavar='SOURCE', type=source_branch,
                        help='local for the installed package (default), or BRANCH:latest to fetch a branch '
                             'with Git, for example dev:latest')
    parser.add_argument('--direct', dest='jump', action='store_const', const=None,
                        help='connect without a jump host')
    parser.add_argument('--verbose', action='store_true', help='show executed commands')
    args = parser.parse_args(argv)

    configure_deploy_logging()
    return deploy(args)


if __name__ == '__main__':
    sys.exit(main())

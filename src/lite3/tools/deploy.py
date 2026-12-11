"""Deploy the Lite3 development server over SSH."""
import argparse
import codecs
import io
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from rich.console import Console
from rich.text import Text

from lite3._logging import Lite3RichHandler, rich_console


LOG = logging.getLogger('lite3.deploy')
REMOTE_HELPER = Path(__file__).resolve().parent / 'remote' / 'deploy_helper.py'
DEFAULT_REPOSITORY = 'https://github.com/zmjlucas/lite3-dev-server.git'
SSH_WRAPPER = '''\
#!/usr/bin/env python3
import os
import shlex
import sys
from rich.console import Console
from rich.text import Text

class TraceConsole(Console):
    def on_broken_pipe(self):
        self.quiet = True

name = os.path.basename(sys.argv[0]).upper()
binary = os.environ['LITE3_DEPLOY_' + name + '_BIN']
options = ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=60',
           '-o', 'ControlPath=' + os.environ['LITE3_DEPLOY_CONTROL_PATH']]
command = [binary] + options + sys.argv[1:]
if os.environ.get('LITE3_DEPLOY_VERBOSE') == '1':
    message = '[command] ' + ' '.join(shlex.quote(part) for part in command)
    TraceConsole(stderr=True, force_terminal=False if os.environ.get('NO_COLOR') or
                 os.environ.get('TERM') == 'dumb' else None).print(Text(message, style='dim'), soft_wrap=True)
os.execv(binary, command)
'''
LAUNCHER_TRACER = '''\
import os
import runpy
import shlex
import subprocess
import sys
from rich.console import Console
from rich.text import Text

class TraceConsole(Console):
    def on_broken_pipe(self):
        self.quiet = True

sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))

class TracedPopen(subprocess.Popen):
    def __init__(self, args, *popen_args, **kwargs):
        if isinstance(args, (str, bytes, os.PathLike)):
            text = os.fsdecode(args)
        else:
            text = ' '.join(shlex.quote(os.fsdecode(part)) for part in args)
        message = '[command] ' + text
        TraceConsole(stderr=True, force_terminal=False if os.environ.get('NO_COLOR') or
                     os.environ.get('TERM') == 'dumb' else None).print(Text(message, style='dim'), soft_wrap=True)
        super().__init__(args, *popen_args, **kwargs)

subprocess.Popen = TracedPopen
runpy.run_path(sys.argv[0], run_name='__main__')
'''


def color_text(text, color, stream):
    terminal = rich_console(stream)
    buffer = io.StringIO()
    console = Console(file=buffer, force_terminal=terminal.is_terminal,
                      color_system=terminal.color_system, no_color=terminal.no_color)
    styles = {'31': 'red', '32': 'green', '33': 'yellow', '35': 'magenta',
              '36': 'cyan', '90': 'bright_black'}
    console.print(Text(text, style=styles.get(color, 'default')), end='', soft_wrap=True)
    return buffer.getvalue()


def level_prefix(level, stream):
    label = '[{}]'.format(level)
    colors = {'info': '36', 'notice': '35', 'warning': '33', 'error': '31'}
    return color_text(label, colors.get(level, '0'), stream)


def log_command(command, verbose):
    if verbose:
        text = '[command] ' + ' '.join(shlex.quote(str(part)) for part in command)
        rich_console(sys.stderr).print(Text(text, style='dim'), soft_wrap=True)


SUPPRESSED_LAUNCHER_LINES = (
    "Use the same launcher with 'service status <SSH-target>' to inspect the service.",
    "Run 'service restart <SSH-target>' to apply the deployment now. Use the deployed --remote-port.",
    'The launcher reports conflicting processes for you to resolve.',
    "Run 'service logs <SSH-target>' to view recent logs.",
    'Service management uses sudo to inspect all listener owners and the journal.',
)
ENABLED_LINE = 'Enabled lite3-dev-server.service for every boot.'
RESTART_PREFIX = 'Restarted lite3-dev-server.service (PID '


def wait_for_launcher_line(text):
    """Buffer only lines needing formatting; let interactive prompts through."""
    return (any(line.startswith(text) for line in SUPPRESSED_LAUNCHER_LINES + (ENABLED_LINE,))
            or RESTART_PREFIX.startswith(text) or text.startswith(RESTART_PREFIX))


def format_launcher_line(line, stream):
    if line in SUPPRESSED_LAUNCHER_LINES:
        return None
    if line == ENABLED_LINE:
        return color_text('[info] ' + line, '32', stream)
    restart = re.fullmatch(
        r'(Restarted lite3-dev-server\.service \(PID \d+\)\. HTTP ready on port \d+:) '
        r'environment=([^,]+), mode=([^,]+), build=(\S+)', line)
    if restart:
        header, environment, mode, build = restart.groups()
        return '{} {}\n       environment={}\n       mode={}\n       build={}'.format(
            level_prefix('info', stream), header, environment, mode, build)
    return level_prefix('info', stream) + ' ' + line


def write_launcher_output(text, previous=''):
    """Keep line feeds at the left margin when SSH puts the terminal in raw mode."""
    if text == '\n' and previous == '\r' and os.name == 'nt' and hasattr(sys.stdout, 'buffer'):
        # The text stream would add a second carriage return on Windows.
        sys.stdout.flush()
        encoder = codecs.getincrementalencoder(sys.stdout.encoding or 'utf-8')(sys.stdout.errors or 'strict')
        encoder.encode('')  # The text stream already wrote any byte order mark.
        sys.stdout.buffer.write(encoder.encode('\n'))
        return
    if '\n' in text and os.name == 'posix' and sys.stdout.isatty():
        import termios
        flags = termios.tcgetattr(sys.stdout.fileno())[1]
        if not (flags & termios.OPOST and flags & termios.ONLCR):
            text = text.replace('\n', '\r\n')
            if previous == '\r' and text.startswith('\r\n'):
                text = text[1:]
    sys.stdout.write(text)


def stream_launcher(command, env, verbose=False):
    """Show child output immediately and capture the deployed build identifier."""
    if verbose:
        command = command[:2] + [env['LITE3_DEPLOY_TRACER']] + command[2:]
        env = dict(env, LITE3_DEPLOY_VERBOSE='0')
    log_command(command, verbose)
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE)
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    pending = ''
    emitted = False
    build = None
    try:
        while True:
            chunk = os.read(process.stdout.fileno(), 4096)
            parts = decoder.decode(chunk, final=not chunk).split('\n')
            for index, part in enumerate(parts):
                pending += part
                if emitted:
                    sys.stdout.write(part)
                if index < len(parts) - 1:
                    line = pending.rstrip('\r')
                    if emitted:
                        write_launcher_output('\n', pending[-1:])
                    else:
                        formatted = format_launcher_line(line, sys.stdout) if line else ''
                        if formatted is not None:
                            write_launcher_output(formatted + '\n')
                    match = re.fullmatch(r'Deployed build: (sha256:[0-9a-f]{64})', line)
                    if match:
                        build = match.group(1)
                    pending = ''
                    emitted = False
                elif pending and not emitted and not wait_for_launcher_line(pending.rstrip('\r')):
                    sys.stdout.write(level_prefix('info', sys.stdout) + ' ' + pending)
                    emitted = True
            sys.stdout.flush()
            if not chunk:
                break
        if pending:
            if emitted:
                write_launcher_output('\n', pending[-1:])
            else:
                formatted = format_launcher_line(pending.rstrip('\r'), sys.stdout)
                if formatted is not None:
                    write_launcher_output(formatted + '\n')
            sys.stdout.flush()
        returncode = process.wait()
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    finally:
        process.stdout.close()
    if returncode:
        raise subprocess.CalledProcessError(returncode, command)
    return build


def remote_action(target, route, action, helper, env):
    result = subprocess.run(['ssh'] + route + [target, 'python3 - ' + action], input=helper,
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
                    subprocess.run(clone, env=env, check=True)
                except subprocess.CalledProcessError:
                    LOG.warning('If the repository is unreachable, add --offline to deploy '
                                'the installed package.')
                    raise
                rev_parse = [git, '-C', str(source), 'rev-parse', 'HEAD']
                log_command(rev_parse, args.verbose)
                revision = subprocess.check_output(rev_parse, text=True, env=env).strip()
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
            LOG.info('%s', idle)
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
            LOG.info('%s', idle)
            legacy = subprocess.run(['ssh'] + ssh_route + [args.target,
                                    'systemctl show --property=ActiveState --value '
                                    'lite3-camera-server.service 2>/dev/null || true'],
                                    stdout=subprocess.PIPE, text=True, env=env, check=True).stdout.strip()
            if legacy in ('active', 'activating', 'deactivating', 'reloading'):
                LOG.warning('Stopping the legacy camera service before starting the dev-server.')
                subprocess.run(['ssh', '-tt'] + ssh_route + [args.target,
                               'sudo -v && sudo -n systemctl stop lite3-camera-server.service'],
                               env=env, check=True)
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
                LOG.info('✔ Deployment succeeded.')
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

    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    LOG.handlers.clear()
    for stream in (sys.stdout, sys.stderr):
        handler = Lite3RichHandler(stream)
        if stream is sys.stdout:
            handler.addFilter(lambda record: record.levelno < logging.WARNING)
        else:
            handler.setLevel(logging.WARNING)
        LOG.addHandler(handler)
    return deploy(args)


if __name__ == '__main__':
    sys.exit(main())

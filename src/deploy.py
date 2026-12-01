"""Deploy the current upstream Lite3 development server over SSH."""
import argparse
import codecs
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


LOG = logging.getLogger('lite3.deploy')
REMOTE_HELPER = Path(__file__).resolve().parent / 'remote' / 'deploy_helper.py'
DEFAULT_REPOSITORY = 'https://github.com/zmjlucas/lite3-dev-server.git'
SSH_WRAPPER = '''\
#!/usr/bin/env python3
import os
import sys

name = os.path.basename(sys.argv[0]).upper()
binary = os.environ['LITE3_DEPLOY_' + name + '_BIN']
options = ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=60',
           '-o', 'ControlPath=' + os.environ['LITE3_DEPLOY_CONTROL_PATH']]
os.execv(binary, [binary] + options + sys.argv[1:])
'''


def level_prefix(level, stream):
    label = '[{}]'.format(level)
    colors = {'info': '36', 'warning': '33', 'error': '31'}
    if stream.isatty() and not os.environ.get('NO_COLOR') and os.environ.get('TERM') != 'dumb':
        return '\x1b[{}m{}\x1b[0m'.format(colors.get(level, '0'), label)
    return label


class LogFormatter(logging.Formatter):
    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def format(self, record):
        return '{} {}'.format(level_prefix(record.levelname.lower(), self.stream), record.getMessage())


def stream_launcher(command, env):
    """Show child output immediately and capture the deployed build identifier."""
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE)
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    pending = ''
    at_start = True
    build = None
    try:
        while True:
            chunk = os.read(process.stdout.fileno(), 4096)
            parts = decoder.decode(chunk, final=not chunk).split('\n')
            for index, part in enumerate(parts):
                if part:
                    if at_start:
                        sys.stdout.write(level_prefix('info', sys.stdout) + ' ')
                    sys.stdout.write(part)
                    pending += part
                    at_start = False
                if index < len(parts) - 1:
                    sys.stdout.write('\n')
                    match = re.fullmatch(r'Deployed build: (sha256:[0-9a-f]{64})', pending.rstrip('\r'))
                    if match:
                        build = match.group(1)
                    pending = ''
                    at_start = True
            sys.stdout.flush()
            if not chunk:
                break
        if not at_start:
            sys.stdout.write('\n')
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
    git = shutil.which('git')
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
            if not git:
                raise FileNotFoundError('Install Git to fetch the deployment source.')
            wrappers = work / 'bin'
            wrappers.mkdir()
            for name in ('ssh', 'scp'):
                wrapper = wrappers / name
                wrapper.write_text(SSH_WRAPPER, encoding='utf-8')
                wrapper.chmod(0o755)
            env.update(PATH=str(wrappers) + os.pathsep + env.get('PATH', ''),
                       LITE3_DEPLOY_SSH_BIN=ssh, LITE3_DEPLOY_SCP_BIN=scp,
                       LITE3_DEPLOY_CONTROL_PATH=control_path)

            source = work / 'source'
            LOG.info('Cloning %s (branch %s)...', repository, args.branch)
            subprocess.run([git, 'clone', '--quiet', '--depth', '1', '--branch', args.branch,
                            '--', repository, str(source)], env=env, check=True)
            revision = subprocess.check_output([git, '-C', str(source), 'rev-parse', 'HEAD'],
                                               text=True, env=env).strip()
            LOG.info('Upstream revision: %s', revision)
            launcher = [sys.executable, '-B', str(source / 'src' / 'launcher.py')]
            upload = (launcher + ['deploy', args.target] + launcher_route +
                      ['--backend', 'realsense', '--wide-angle-host', '192.168.1.120',
                       '--env', 'dist', '--control-mode', 'hardware', '--dog-host', '192.168.1.120',
                       '--dog-state-port', '43897', '--dog-state-interface', 'eth0'])
            restart = launcher + ['service', 'restart', args.target] + launcher_route

            if args.dry_run:
                LOG.info('Previewing deployment and service restart; no SSH connection will be made.')
                stream_launcher(upload + ['--dry-run'], env)
                stream_launcher(restart + ['--dry-run'], env)
            else:
                LOG.info('Connecting to %s%s. SSH and sudo can ask for passwords.', args.target,
                         ' through ' + args.jump if args.jump else ' directly')
                LOG.info('Profile: RealSense and wide-angle cameras; hardware control; dog state on eth0.')
                LOG.info('Checking robot control before deployment...')
                LOG.info('%s', remote_action(args.target, ssh_route, 'idle', helper, env))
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
                build = stream_launcher(upload, env)
                if not build:
                    raise RuntimeError('Could not identify the deployed build; the service was not restarted.')
                LOG.info('Checking robot control before restart...')
                LOG.info('%s', remote_action(args.target, ssh_route, 'idle', helper, env))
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
                stream_launcher(restart + ['--expect-build', build], env)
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
            if not args.dry_run:
                running = 'unknown'
                if ssh:
                    control = [ssh, '-o', 'ControlPath=' + control_path] + ssh_route
                    try:
                        checked = subprocess.run(control + ['-O', 'check', args.target],
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                        if checked.returncode == 0:
                            result = subprocess.run(control + ['-o', 'ControlMaster=no', '-o', 'BatchMode=yes',
                                                    '-o', 'ConnectTimeout=5', args.target, 'python3 - commit'],
                                                    input=helper, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                    text=True, timeout=7)
                            if result.returncode == 0 and re.fullmatch(r'[0-9a-f]{6}', result.stdout.strip()):
                                running = result.stdout.strip()
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if code == 0:
                    LOG.info('✅ Deployment succeeded.')
                else:
                    LOG.error('❌ Deployment failed (exit %s).', code)
                if code == 0 and running == 'unknown':
                    LOG.warning('The running dev-server commit could not be verified.')
                LOG.info('Running dev-server commit: %s', running)
                tunnel = ['lite3-launcher', 'view', args.target] + launcher_route + [
                    '--existing-only', '--url-only', '--local-port', '18080']
                LOG.info('For a USB hotspot, keep this SSH tunnel open:')
                LOG.info('%s', ' '.join(shlex.quote(part) for part in tunnel))
                LOG.info('Connect to http://127.0.0.1:18080 while the tunnel is open.')
            if ssh and not args.dry_run:
                try:
                    subprocess.run([ssh, '-o', 'ControlPath=' + control_path] + ssh_route +
                                   ['-O', 'exit', args.target], stdout=subprocess.DEVNULL,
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
    parser.add_argument('--branch', default='main', help='upstream Git branch to deploy (default: main)')
    parser.add_argument('--direct', dest='jump', action='store_const', const=None,
                        help='connect without a jump host')
    parser.add_argument('--dry-run', action='store_true', help='clone upstream and print planned commands')
    args = parser.parse_args(argv)

    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    LOG.handlers.clear()
    for stream in (sys.stdout, sys.stderr):
        handler = logging.StreamHandler(stream)
        handler.setFormatter(LogFormatter(stream))
        if stream is sys.stdout:
            handler.addFilter(lambda record: record.levelno < logging.WARNING)
        else:
            handler.setLevel(logging.WARNING)
        LOG.addHandler(handler)
    return deploy(args)


if __name__ == '__main__':
    sys.exit(main())

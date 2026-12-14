"""Render deployment logs while forwarding interactive launcher output."""
import codecs
import locale
import logging
import os
import re
import shlex
import subprocess
import sys
import threading

from rich.text import Text
from lite3._logging import Lite3RichHandler


LOG = logging.getLogger('lite3.deploy')
COMMAND_LOG = logging.getLogger('lite3.deploy.command')

SUPPRESSED_LAUNCHER_LINES = (
    "Use the same launcher with 'service status <SSH-target>' to inspect the service.",
    "Run 'service restart <SSH-target>' to apply the deployment now. Use the deployed --remote-port.",
    'The launcher reports conflicting processes for you to resolve.',
    "Run 'service logs <SSH-target>' to view recent logs.",
    'Service management uses sudo to inspect all listener owners and the journal.',
)
ENABLED_LINE = 'Enabled lite3-dev-server.service for every boot.'
RESTART_PREFIX = 'Restarted lite3-dev-server.service (PID '
BUILD_PREFIX = 'Deployed build: '
WARNING_PREFIXES = ('Listener conflict:', 'Legacy service conflict:')
ERROR_PREFIXES = ('access denied', 'permission denied', 'restart refused', 'diagnostic unavailable',
                  'service status failed:', 'service logs failed:', 'service restart failed:',
                  'service prepare failed:',
                  'deployment stopped:', 'dev server boot service installation failed:',
                  'error:', 'fatal:', 'ssh:')


def write_launcher_output(text, previous='', stream=None):
    """Keep line feeds at the left margin when SSH puts the terminal in raw mode."""
    stream = sys.stdout if stream is None else stream
    if text == '\n' and previous == '\r' and os.name == 'nt' and hasattr(stream, 'buffer'):
        stream.flush()
        encoder = codecs.getincrementalencoder(stream.encoding or 'utf-8')(stream.errors or 'strict')
        encoder.encode('')
        stream.buffer.write(encoder.encode('\n'))
        return
    if '\n' in text and os.name == 'posix' and stream.isatty():
        import termios
        flags = termios.tcgetattr(stream.fileno())[1]
        if not (flags & termios.OPOST and flags & termios.ONLCR):
            text = text.replace('\n', '\r\n')
            if previous == '\r' and text.startswith('\r\n'):
                text = text[1:]
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = stream.encoding or 'utf-8'
        stream.write(text.encode(encoding, 'backslashreplace').decode(encoding))


class _StreamingHandler(Lite3RichHandler):
    """Render partial records without delaying prompts or adding a newline."""

    def emit(self, record):
        with self.console.capture() as captured:
            super().emit(record)
        text = captured.get()
        if getattr(record, 'partial', False) and text.endswith('\n'):
            text = text[:-1]
        try:
            write_launcher_output(text, stream=self.console.file)
            self.console.file.flush()
        except BrokenPipeError:
            self.console.on_broken_pipe()


def configure_deploy_logging():
    """Send deployment information and errors to their respective streams."""
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    output = _StreamingHandler(sys.stdout)
    output.addFilter(lambda record: record.levelno < logging.WARNING and not getattr(record, 'stderr', False))
    errors = _StreamingHandler(sys.stderr)
    errors.addFilter(lambda record: record.levelno >= logging.WARNING or getattr(record, 'stderr', False))
    LOG.handlers = [output, errors]

    command = Lite3RichHandler(sys.stderr)
    command.console.width = 1000000
    command.console.height = 25
    COMMAND_LOG.setLevel(logging.DEBUG)
    COMMAND_LOG.propagate = False
    COMMAND_LOG.handlers = [command]


def log_command(command, verbose):
    if verbose:
        COMMAND_LOG.debug('[command] %s', ' '.join(shlex.quote(str(part)) for part in command))


def wait_for_launcher_line(text):
    """Buffer complete status lines while allowing other output to stream."""
    prefixes = SUPPRESSED_LAUNCHER_LINES + WARNING_PREFIXES + (ENABLED_LINE, RESTART_PREFIX, BUILD_PREFIX)
    value = text.lower()
    return (any(prefix.startswith(text) for prefix in prefixes) or text.startswith(
        WARNING_PREFIXES + (RESTART_PREFIX, BUILD_PREFIX)) or
        any(prefix.startswith(value) or value.startswith(prefix) for prefix in ERROR_PREFIXES))


def log_launcher_line(line):
    if line in SUPPRESSED_LAUNCHER_LINES:
        return
    if line == ENABLED_LINE:
        LOG.info('%s', line, extra={'rich_style': 'green'})
        return
    if line.startswith(WARNING_PREFIXES):
        LOG.warning('%s', line)
        return
    if line.lower().startswith(ERROR_PREFIXES):
        LOG.error('%s', line)
        return
    restart = re.fullmatch(
        r'(Restarted lite3-dev-server\.service \(PID \d+\)\. HTTP ready on port \d+:) '
        r'environment=([^,]+), mode=([^,]+), build=(\S+)', line)
    if restart:
        header, environment, mode, build = restart.groups()
        LOG.info('%s\nenvironment=%s\nmode=%s\nbuild=%s', header, environment, mode, build,
                 extra={'rich_style': 'green'})
        return
    LOG.info('%s', line)


def log_stderr_line(line):
    """Render child log records once and classify direct command errors."""
    line = Text.from_ansi(line).plain
    record = re.fullmatch(r'\d\d:\d\d:\d\d (DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+([\w.]+): (.*)', line)
    if record and record.group(2) == COMMAND_LOG.name:
        COMMAND_LOG.debug('%s', record.group(3))
    elif record and record.group(2).startswith('lite3.'):
        LOG.log(getattr(logging, record.group(1)), '%s', record.group(3), extra={'stderr': True})
    elif line.lower().startswith(ERROR_PREFIXES):
        LOG.error('%s', line, extra={'stderr': True})
    else:
        LOG.info('%s', line, extra={'stderr': True})


def wait_for_stderr_line(text):
    """Buffer formatted records and known error lines before choosing a level."""
    timestamp = '00:00:00 '
    if len(text) <= len(timestamp) and all(a == b or (b == '0' and a.isdigit())
                                           for a, b in zip(text, timestamp)):
        return True
    if re.match(r'^\d\d:\d\d:\d\d ', text):
        return True
    value = text.lower()
    return any(prefix.startswith(value) or value.startswith(prefix) for prefix in ERROR_PREFIXES)


def _forward_stream(stream, stderr=False, encoding='utf-8'):
    """Render complete lines and show partial output without delaying prompts."""
    decoder = codecs.getincrementaldecoder('utf-8')('surrogateescape' if stderr else 'replace')
    fallback = codecs.getincrementaldecoder(encoding)('replace') if stderr else None
    pending = ''
    emitted = False
    build = None
    target = sys.stderr if stderr else sys.stdout
    while True:
        try:
            chunk = os.read(stream.fileno(), 4096)
        except OSError:
            if stderr:
                break
            raise
        decoded = decoder.decode(chunk, final=not chunk)
        if stderr:
            # Python wrappers use UTF-8; Git and SSH can use the system locale.
            parts = []
            for section in re.split(r'([\udc80-\udcff]+)', decoded):
                if not section:
                    continue
                if '\udc80' <= section[0] <= '\udcff':
                    parts.append(fallback.decode(section.encode('utf-8', 'surrogateescape')))
                else:
                    while section and fallback.getstate()[0] and ord(section[0]) < 128:
                        parts.append(fallback.decode(section[0].encode('ascii')))
                        section = section[1:]
                    if section and fallback.getstate()[0]:
                        parts.append(fallback.decode(b'', final=True))
                        fallback.reset()
                    parts.append(section)
            if not chunk:
                parts.append(fallback.decode(b'', final=True))
            decoded = ''.join(parts)
        parts = decoded.split('\n')
        for index, part in enumerate(parts):
            pending += part
            if emitted:
                write_launcher_output(part, stream=target)
            if index < len(parts) - 1:
                line = pending.rstrip('\r')
                if emitted:
                    write_launcher_output('\n', pending[-1:], stream=target)
                elif line:
                    if stderr:
                        log_stderr_line(line)
                    else:
                        log_launcher_line(line)
                else:
                    write_launcher_output('\n', stream=target)
                if not stderr:
                    match = re.fullmatch(r'Deployed build: (sha256:[0-9a-f]{64})', line)
                    if match:
                        build = match.group(1)
                pending = ''
                emitted = False
            elif pending and not emitted:
                value = pending.rstrip('\r')
                waiting = wait_for_stderr_line(value) if stderr else wait_for_launcher_line(value)
                if pending.endswith('\r') and any(prefix.startswith(value.lower()) and not value.lower().startswith(prefix)
                                                    for prefix in ERROR_PREFIXES):
                    waiting = False
                if not waiting:
                    LOG.info('%s', pending.rstrip('\r'), extra={'partial': True, 'stderr': stderr})
                    if pending.endswith('\r'):
                        write_launcher_output('\r', stream=target)
                    emitted = True
        target.flush()
        if not chunk:
            break
    if pending:
        if emitted:
            write_launcher_output('\n', pending[-1:], stream=target)
        elif stderr:
            log_stderr_line(pending.rstrip('\r'))
        else:
            log_launcher_line(pending.rstrip('\r'))
        target.flush()
    return build


def run_with_logged_stderr(command, **options):
    """Keep subprocess prompts immediate while rendering their diagnostics."""
    environment = dict(os.environ if options.get('env') is None else options['env'])
    environment['PYTHONIOENCODING'] = 'utf-8'
    options['env'] = environment
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, 'rb') as reader, os.fdopen(write_fd, 'wb') as writer:
        errors = threading.Thread(target=_forward_stream,
                                  args=(reader, True, locale.getpreferredencoding(False)), daemon=True)
        errors.start()
        try:
            return subprocess.run(command, stderr=writer, **options)
        finally:
            writer.close()
            errors.join(timeout=1)


def stream_launcher(command, env, verbose=False):
    """Show launcher output immediately and capture the deployed build identifier."""
    env = dict(env, PYTHONIOENCODING='utf-8')
    if verbose:
        command = command[:2] + [env['LITE3_DEPLOY_TRACER']] + command[2:]
        env = dict(env, LITE3_DEPLOY_VERBOSE='0')
    log_command(command, verbose)
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = threading.Thread(target=_forward_stream,
                              args=(process.stderr, True, locale.getpreferredencoding(False)), daemon=True)
    errors.start()
    try:
        build = _forward_stream(process.stdout)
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
        errors.join(timeout=1)
        process.stderr.close()
    if returncode:
        raise subprocess.CalledProcessError(returncode, command)
    return build

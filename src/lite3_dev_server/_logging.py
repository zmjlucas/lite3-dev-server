"""Package-scoped logging that does not hold up HTTP control or cleanup."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from contextvars import Context, ContextVar, copy_context
import copy
import logging
import math
import os
import queue
import sys
import threading
import time
from typing import IO, Iterator, Optional, Tuple, Union


_LOGGER = logging.getLogger('lite3_dev_server')
_CLI_STDERR: ContextVar[bool] = ContextVar('lite3_cli_stderr', default=False)
_COLORS = {
    logging.DEBUG: '\033[90m',
    logging.INFO: '\033[36m',
    logging.WARNING: '\033[33m',
    logging.ERROR: '\033[31m',
    logging.CRITICAL: '\033[1;31m',
}
_RESET = '\033[0m'
_SOLUTION = '\n\nPossible Solution:'


def _supports_color(stream: object) -> bool:
    if os.environ.get('NO_COLOR') or os.environ.get('TERM') == 'dumb':
        return False
    try:
        return bool(getattr(stream, 'isatty', lambda: False)())
    except (OSError, ValueError):
        return False


def _color_diagnostic(text: str) -> str:
    """Color the warning header and the solution, preserving trailing newlines."""
    headline, separator, solution = text.partition(_SOLUTION)
    if not separator:
        return text
    ending = '\n' if solution.endswith('\n') else ''
    if ending:
        solution = solution[:-1]
    return ('\033[33m' + headline + _RESET + '\n\n\033[32mPossible Solution:' +
            solution + _RESET + ending)


class _Formatter(logging.Formatter):
    def __init__(self, color: bool) -> None:
        super().__init__('%(asctime)s %(levelname)-8s %(name)s: %(message)s', datefmt='%H:%M:%S')
        self._color = color

    def format(self, record: logging.LogRecord) -> str:
        formatted = copy.copy(record)
        formatted.name = formatted.name.replace('lite3_dev_server', 'lite3', 1)
        if (self._color and record.levelno == logging.WARNING and
                record.name.endswith('lite3_dev_server.diagnostics') and
                _SOLUTION in record.getMessage()):
            return _color_diagnostic(super().format(formatted))
        if self._color:
            color = _COLORS.get(record.levelno, '')
            if color:
                formatted.levelname = color + record.levelname + _RESET
        return super().format(formatted)


class _DefaultHandler(logging.Handler):
    """Write to stderr unless the application has configured a handler."""

    _lite3_default_handler = True

    def __init__(self) -> None:
        super().__init__()
        self.color: Optional[bool] = None
        self.fallback = True
        self._thread_context = threading.local()

    def _other_handler_exists(self, record: logging.LogRecord) -> bool:
        # Handler.handle() holds the handler lock. Acquiring logging's module
        # lock here can deadlock against concurrent logging configuration.
        origin = getattr(self._thread_context, 'logger', None)
        if not isinstance(origin, logging.Logger) or origin.name != record.name:
            origin = logging.Logger.manager.loggerDict.get(record.name)
        current: Optional[logging.Logger] = origin if isinstance(origin, logging.Logger) else _LOGGER
        while current is not None:
            if any(handler is not self for handler in current.handlers):
                return True
            if not current.propagate:
                break
            current = current.parent
        return False

    def emit(self, record: logging.LogRecord) -> None:
        forced = getattr(self._thread_context, 'cli', False)
        if not forced and self.fallback and self._other_handler_exists(record):
            return
        try:
            stream = getattr(self._thread_context, 'stream', sys.stderr)
            color = _supports_color(stream) if self.color is None else self.color
            stream.write(_Formatter(color).format(record) + '\n')
            stream.flush()
        except Exception:
            self.handleError(record)


def _default_handler() -> _DefaultHandler:
    for handler in _LOGGER.handlers:
        if getattr(handler, '_lite3_default_handler', False):
            return handler  # type: ignore[return-value]
    handler = _DefaultHandler()
    _LOGGER.addHandler(handler)
    return handler


_HANDLER = _default_handler()


def _diagnostic_color_enabled() -> bool:
    """Use the same color preference for terminal warnings and SDK logs."""
    return _supports_color(sys.stderr) if _HANDLER.color is None else _HANDLER.color


_Event = Tuple[logging.Logger, int, str, Tuple[object, ...], IO[str], Context]


class _Dispatcher:
    """A bounded, best-effort queue; a stuck handler cannot block a request."""

    def __init__(self, cli: bool = False) -> None:
        self._cli = cli
        self._queue: queue.Queue[_Event] = queue.Queue(maxsize=256)
        self._start_lock = threading.Lock()
        self._started = False

    def submit(self, event: _Event) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            return
        if self._started or not self._start_lock.acquire(blocking=False):
            return
        try:
            if not self._started:
                threading.Thread(target=self._run, name='lite3-log-dispatch', daemon=True).start()
                self._started = True
        finally:
            self._start_lock.release()

    def _run(self) -> None:
        while True:
            logger, level, message, args, stream, context = self._queue.get()
            try:
                context.run(self._deliver, logger, level, message, args, stream)
            except BaseException:
                # A user handler is outside the SDK's control and may fail.
                pass
            finally:
                self._queue.task_done()

    def _deliver(self, logger: logging.Logger, level: int, message: str,
                 args: Tuple[object, ...], stream: IO[str]) -> None:
        local = _HANDLER._thread_context
        local.logger = logger
        local.stream = stream
        local.cli = self._cli
        try:
            if self._cli:
                record = logger.makeRecord(logger.name, level, '', 0, message, args, None)
                _HANDLER.handle(record)
            else:
                logger.log(level, message, *args)
        finally:
            del local.logger
            del local.stream
            del local.cli

    def flush(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True


_SDK_DISPATCHER = _Dispatcher()
_WARNING_DISPATCHER = _Dispatcher()
_CLI_DISPATCHER = _Dispatcher(cli=True)


def _after_fork() -> None:
    # The child inherits queues but not their worker threads.
    global _SDK_DISPATCHER, _WARNING_DISPATCHER, _CLI_DISPATCHER
    _HANDLER._thread_context = threading.local()
    _SDK_DISPATCHER = _Dispatcher()
    _WARNING_DISPATCHER = _Dispatcher()
    _CLI_DISPATCHER = _Dispatcher(cli=True)


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork)


def safe_log(logger: logging.Logger, level: int, message: str, *args: object) -> None:
    """Queue SDK logs without invoking external handlers on a control thread."""
    try:
        if logger.disabled or logging.root.manager.disable >= level or level < logger.getEffectiveLevel():
            return
        dispatcher = (_CLI_DISPATCHER if _CLI_STDERR.get() else
                      _WARNING_DISPATCHER if level >= logging.WARNING else _SDK_DISPATCHER)
        dispatcher.submit((logger, level, message, args, sys.stderr, copy_context()))
    except Exception:
        # A logging failure must not alter request, lease or cleanup behavior.
        pass


def _flush_logging(timeout: float = 0.2) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    warning_flushed = _WARNING_DISPATCHER.flush(max(0.0, deadline - time.monotonic()))
    sdk_flushed = _SDK_DISPATCHER.flush(max(0.0, deadline - time.monotonic()))
    cli_flushed = _CLI_DISPATCHER.flush(max(0.0, deadline - time.monotonic()))
    return warning_flushed and sdk_flushed and cli_flushed


def flush_diagnostics(timeout: float) -> bool:
    """Give pending warnings a bounded opportunity to appear after cleanup."""
    return _WARNING_DISPATCHER.flush(timeout)


def flush_logging(*, timeout: float = 0.2) -> bool:
    """Wait up to ``timeout`` seconds for queued Lite3 logs to be delivered."""
    valid = isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
    try:
        valid = valid and math.isfinite(timeout) and timeout >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('timeout must be finite and non-negative')
    return _flush_logging(timeout)


@contextmanager
def cli_stderr() -> Iterator[None]:
    """Keep CLI diagnostics on stderr even in an application using stdout logs."""
    token = _CLI_STDERR.set(True)
    try:
        yield
    finally:
        _CLI_STDERR.reset(token)
        # CLI cleanup has already run; bound the wait for pending diagnostics.
        _CLI_DISPATCHER.flush(0.2)


atexit.register(_flush_logging)


def configure_logging(*, level: Union[int, str] = logging.INFO, color: Optional[bool] = None) -> None:
    """Configure Lite3's terminal handler without changing the root logger.

    ``color=None`` detects an interactive terminal and honors ``NO_COLOR``.
    Set ``color`` explicitly to force or disable ANSI colors. Applications that
    configure their own logging can use the ``lite3_dev_server`` logger directly.
    """
    if _HANDLER not in _LOGGER.handlers:
        _LOGGER.addHandler(_HANDLER)
    _HANDLER.color = color
    _HANDLER.fallback = False
    _LOGGER.setLevel(level)
    _LOGGER.propagate = False
    for name in ('lite3_dev_server', 'lite3_dev_server.http',
                 'lite3_dev_server.diagnostics', 'lite3_dev_server.cli'):
        logging.getLogger(name).disabled = False

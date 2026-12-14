"""Rich handlers shared by Lite3 applications and the SDK."""
from __future__ import annotations

import logging
import os
from typing import IO, Optional, TYPE_CHECKING

from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from rich.console import ConsoleRenderable
    from rich.traceback import Traceback


class Lite3Console(Console):
    """Keep a closed log stream from changing the process output."""

    def on_broken_pipe(self) -> None:
        self.quiet = True


def rich_console(stream: Optional[IO[str]], color: Optional[bool] = None) -> Console:
    """Render to the selected stream and detect its terminal capabilities."""
    disabled = color is False or (color is None and
                                  (os.environ.get('NO_COLOR') or os.environ.get('TERM') == 'dumb'))
    try:
        terminal = bool(getattr(stream, 'isatty', lambda: False)())
        failed = False
    except (OSError, ValueError):
        terminal, failed = False, True
    return Lite3Console(file=stream, stderr=stream is None, force_jupyter=False,
                        force_terminal=False if disabled or (failed and color is None) else color,
                        color_system=None if disabled else 'standard' if color is True else 'auto',
                        no_color=False if color is True else None,
                        width=None if terminal else 200)


class Lite3RichHandler(RichHandler):
    """Render a log record with its source logger and severity."""

    def __init__(self, stream: Optional[IO[str]], color: Optional[bool] = None) -> None:
        super().__init__(console=rich_console(stream, color), show_path=False,
                         omit_repeated_times=False, rich_tracebacks=True,
                         log_time_format='%H:%M:%S')
        self.setFormatter(logging.Formatter('%(name)s: %(message)s'))

    def render_message(self, record: logging.LogRecord, message: str) -> ConsoleRenderable:
        rendered = super().render_message(record, message)
        if isinstance(rendered, Text) and record.name in ('lite3.deploy', 'lite3.deploy.command', 'lite3.launcher'):
            # Rich recognizes only the IP address and treats part of a build ID as IPv6.
            rendered.highlight_regex(r'(?<![\w./@-])\w[\w.-]*@\w(?:[\w.-]*[\w-])?|\bsha256:[0-9a-f]{64}\b',
                                     style='repr.ipv4')
        style = getattr(record, 'rich_style', None)
        if style is None and record.levelno >= logging.ERROR:
            style = 'red'
        elif style is None and record.levelno >= logging.WARNING:
            style = 'yellow'
        if style and isinstance(rendered, Text):
            start = max(0, len(rendered.plain) - len(record.getMessage()))
            rendered.stylize(style, start)
        return rendered

    def render(self, *, record: logging.LogRecord, traceback: Optional[Traceback],
               message_renderable: ConsoleRenderable) -> ConsoleRenderable:
        rendered = super().render(record=record, traceback=traceback, message_renderable=message_renderable)
        if isinstance(rendered, Table):
            rendered.expand = False
        return rendered


def configure_application_logging(name: str, stream: Optional[IO[str]]) -> None:
    """Configure an application logger without changing the root logger."""
    logger = logging.getLogger(name)
    logger.handlers = [Lite3RichHandler(stream)]
    logger.setLevel(logging.INFO)
    logger.propagate = False

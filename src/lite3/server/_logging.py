"""Configure server and camera worker diagnostics."""
import sys

from lite3._logging import configure_application_logging


def configure_logging():
    configure_application_logging('lite3.server', sys.stderr)

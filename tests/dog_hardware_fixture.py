"""Captured robot feedback for the startup check."""
from pathlib import Path


def captured_startup():
    return bytes.fromhex((Path(__file__).parent / 'fixtures' /
                          'dog-state-sz0udr-ipv4.hex').read_text())[28:]

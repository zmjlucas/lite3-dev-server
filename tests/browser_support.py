"""Find a locally installed Chromium-based browser for browser checks."""
import os
from pathlib import Path
import shutil
import sys


def find_browser():
    candidates = []
    if sys.platform == 'win32':
        for browser in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'):
            for variable in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
                if os.environ.get(variable):
                    candidates.append(Path(os.environ[variable]) / browser)
    elif sys.platform == 'darwin':
        candidates = [Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
                      Path.home() / 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                      Path('/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge')]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    for name in ('google-chrome', 'chromium', 'chromium-browser', 'chrome', 'msedge'):
        candidate = shutil.which(name)
        if candidate:
            return candidate
    raise FileNotFoundError('Chrome, Chromium or Edge was not found. Pass --browser with its executable path.')

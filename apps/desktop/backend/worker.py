"""Frozen entry point for a single Studio instance."""
import json
import os
from pathlib import Path
import runpy
import shutil
import sys


if __name__ == '__main__':
    if 'LITE3_ASKPASS_REPLY' in os.environ:
        from lite3.connection.askpass import answer
        sys.exit(answer())
    if sys.argv[1:] == ['--build-info']:
        from importlib import import_module
        from importlib.metadata import version
        from lite3.deployment import inspect_payload
        from lite3.sdk import BUILD_INFO
        for module in ('lite3.sequence', 'apps.desktop.backend.recordings', 'lite3.recording.channels', 'mcap.reader'):
            import_module(module)
        root = Path(sys._MEIPASS)
        info = json.loads((root / 'studio-build.json').read_text(encoding='utf-8'))
        info.update(sdk=BUILD_INFO._asdict(), server=inspect_payload(root / 'lite3-server.zip')._asdict(),
                    mcap=version('mcap'), ssh=shutil.which('ssh'), scp=shutil.which('scp'))
        print(json.dumps(info))
    else:
        runpy.run_module('apps.desktop.backend.main', run_name='__main__')

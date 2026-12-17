"""Frozen entry point for a single Studio instance."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import sys


if __name__ == '__main__':
    if 'LITE3_ASKPASS_REPLY' in os.environ:
        from lite3.sdk import askpass_answer

        sys.exit(askpass_answer())
    if sys.argv[1:] == ['--build-info']:
        import asyncio
        from importlib import import_module
        from importlib.metadata import version
        from lite3.sdk import BUILD_INFO, Maintenance, Profile

        for module in ('apps.studio.worker.session', 'apps.studio.worker.recordings', 'mcap.reader'):
            import_module(module)
        root = Path(sys._MEIPASS)
        info = json.loads((root / 'studio-build.json').read_text(encoding='utf-8'))
        info['service_sha256'] = hashlib.sha256((root / 'lite3-server.zip').read_bytes()).hexdigest()
        info.update(
            sdk=BUILD_INFO._asdict(),
            server=asyncio.run(Maintenance(Profile()).payload())._asdict(),
            mcap=version('mcap'),
            ssh=shutil.which('ssh'),
            scp=shutil.which('scp'),
        )
        print(json.dumps(info))
    else:
        runpy.run_module('apps.studio.worker.main', run_name='__main__')

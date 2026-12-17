"""Keep the npm and Cargo root versions aligned with VERSION without resolving dependencies."""

import argparse
import json
from pathlib import Path
import re

from scripts.release.policy import version_parts


def synchronize(studio, version, check):
    version_parts(version)
    updates = {}
    for name in ('package.json', 'package-lock.json'):
        path = studio / name
        document = json.loads(path.read_text(encoding='utf-8'))
        entries = [document]
        if name == 'package-lock.json':
            entries.append(document['packages'][''])
        if any(entry['version'] != version for entry in entries):
            for entry in entries:
                entry['version'] = version
            updates[path] = json.dumps(document, ensure_ascii=False, indent=2) + '\n'
    for name in ('Cargo.toml', 'Cargo.lock'):
        path = studio / 'src-tauri' / name
        original = path.read_text(encoding='utf-8')
        updated, count = re.subn(
            r'(?m)^(name = "lite3-studio"\nversion = ")[^"]+("$)', rf'\g<1>{version}\g<2>', original
        )
        if count != 1:
            raise ValueError(f'Cannot locate the Lite3 Studio package in {path}')
        if updated != original:
            updates[path] = updated
    if updates and check:
        raise ValueError(f'Run python -m scripts.release.version to update {list(map(str, updates))}')
    for path, contents in updates.items():
        path.write_text(contents, encoding='utf-8', newline='\n')
        print(f'Updated {path} to {version}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--check', action='store_true', help='Report stale versions and leave files unchanged'
    )
    args = parser.parse_args()
    synchronize(Path('apps/studio'), Path('VERSION').read_text().strip(), args.check)

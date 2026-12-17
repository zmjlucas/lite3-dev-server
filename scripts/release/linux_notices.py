"""Read the Ubuntu copyright files for the runtime shipped inside an AppImage."""

from pathlib import Path
import re


def appimage_notices(bundle: Path, system: Path = Path('/')) -> dict[str, str]:
    # linuxdeploy moves shared objects out of their multiarch directories and
    # rewrites their RPATH. Match the installed names instead of the file hashes.
    binaries = set()
    resources = set()
    for path in (bundle / 'usr').rglob('*'):
        if path.is_symlink() or not path.is_file() or path.name in ('lite3-studio', 'lite3-worker'):
            continue
        if path.suffix in ('.typelib', '.xml', '.override'):
            resources.add(path.name)
        else:
            with path.open('rb') as stream:
                if stream.read(4) == b'\x7fELF':
                    binaries.add(path.name)
    if not binaries:
        raise ValueError('No runtime binaries found in the extracted AppImage')

    # Read the dpkg file lists once. A separate dpkg -S search for each
    # library would scan every installed package for each bundled file.
    names = binaries | resources
    matched = set()
    notices = {}
    common = system / 'usr/share/common-licenses'
    for index in (system / 'var/lib/dpkg/info').glob('*.list'):
        with index.open(encoding='utf-8', errors='replace') as files:
            owned = names.intersection(line.rstrip().rsplit('/', 1)[-1] for line in files)
        if not owned:
            continue
        matched.update(owned)
        package = index.stem.partition(':')[0]
        copyright_file = system / 'usr/share/doc' / package / 'copyright'
        text = copyright_file.read_text(encoding='utf-8', errors='replace')
        notices['AppImage package ' + package] = 'Files: ' + ', '.join(sorted(owned)) + '\n\n' + text
        for license_name in re.findall(r'/usr/share/common-licenses/([\w.-]+)', text):
            license_file = common / license_name.rstrip('.')
            if license_file.is_file():
                notices['Ubuntu common license ' + license_file.name] = license_file.read_text(
                    encoding='utf-8', errors='replace'
                )
    if missing := binaries - matched:
        raise ValueError(f'No installed package owns these AppImage binaries: {sorted(missing)}')
    return notices

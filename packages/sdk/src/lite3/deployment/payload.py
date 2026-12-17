"""Build a self-contained Lite3 server archive from a checkout or wheel."""
import os
import subprocess
import sys
from pathlib import Path
import shutil
import stat
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from lite3.bundle import BUNDLE_FILES, source_path, write_deployment_manifest
from lite3.provenance import BuildInfo, read_manifest
from .dependencies import ARCHIVE_NAME, write_dependency_archive


def embedded_payload() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'lite3-server.zip'
    return Path(__file__).resolve().parents[1] / 'lite3-service.zip'


def build_payload(root: Path, output: Path) -> BuildInfo:
    """Capture the runtime once. Return the identity the extracted service reports."""
    root = root.resolve()
    embedded = embedded_payload()
    if embedded.is_file():
        shutil.copyfile(embedded, output)
        return inspect_payload(output)
    files = [(name, read_deploy_source(source_path(root, name))) for name in BUNDLE_FILES]
    with tempfile.TemporaryDirectory() as staging:
        dependencies = Path(staging) / ARCHIVE_NAME
        write_dependency_archive(root, dependencies, read_deploy_source)
        files.append((ARCHIVE_NAME, dependencies.read_bytes()))
        manifest = Path(staging) / '_build.json'
        build = write_deployment_manifest(root, manifest, files)
        files.append((manifest.name, manifest.read_bytes()))
    with ZipFile(output, 'w') as archive:
        for name, data in files:
            entry = ZipInfo(name)
            entry.compress_type = ZIP_STORED if name == ARCHIVE_NAME else ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, data)
    return build


def read_deploy_source(path: Path) -> bytes:
    """Capture a regular asset without following symlinks in any path component."""
    path = path.absolute()
    if sys.platform == "win32":
        return read_windows_deploy_source(path)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(path.anchor, directory_flags)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        source = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(source).st_mode):
                raise OSError("Deployment source is not a regular file: " + str(path))
            with os.fdopen(source, "rb", closefd=False) as stream:
                return stream.read()
        finally:
            os.close(source)
    finally:
        os.close(directory)


def read_windows_deploy_source(path: Path) -> bytes:
    """Pin each ancestor against replacement and refuse Windows reparse points."""
    if sys.platform != "win32":
        raise OSError("Windows file handles are unavailable on this system")
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class FileInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("creation", wintypes.FILETIME),
                    ("access", wintypes.FILETIME), ("write", wintypes.FILETIME),
                    ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                    ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                    ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    # The basic handle information works on FAT as well as NTFS.
    info = kernel.GetFileInformationByHandle
    info.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInfo)]
    info.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    file_type = kernel.GetFileType
    file_type.argtypes = [wintypes.HANDLE]
    file_type.restype = wintypes.DWORD
    handles = []
    try:
        for component in [*reversed(path.parents), path]:
            is_file = component == path
            # OPEN_EXISTING, OPEN_REPARSE_POINT | BACKUP_SEMANTICS.
            # Sharing only READ denies concurrent writes/deletion/renames while pinned.
            # Directory FILE_TRAVERSE | FILE_READ_ATTRIBUTES participates in sharing checks;
            # a metadata-only (zero-access) handle does not pin the path against replacement.
            handle = create(str(component), 0x80000000 if is_file else 0x20 | 0x80, 1,
                            None, 3, 0x00200000 | 0x02000000, None)
            if handle == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
            attributes = FileInfo()
            if not info(handle, ctypes.byref(attributes)):
                raise ctypes.WinError(ctypes.get_last_error())
            if attributes.attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                raise OSError("Deployment source contains a reparse point: " + str(component))
            is_directory = bool(attributes.attributes & 0x10)
            if is_directory == is_file or file_type(handle) != 1:  # FILE_TYPE_DISK
                raise OSError("Deployment source is not a regular file path: " + str(component))
        # Transfer ownership of the file handle to the Python stream.
        descriptor = msvcrt.open_osfhandle(handles[-1], os.O_RDONLY | os.O_BINARY)
        handles.pop()
        with os.fdopen(descriptor, "rb") as stream:
            return stream.read()
    finally:
        for handle in reversed(handles):
            close(handle)


def inspect_payload(path: Path) -> BuildInfo:
    """Verify the manifest against the same archive that will go to the host."""
    try:
        with ZipFile(path) as archive, tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / '_build.json'
            manifest.write_bytes(archive.read(manifest.name))
            files = [(name, archive.read(name)) for name in archive.namelist() if name != manifest.name]
            build = read_manifest(manifest, files)
    except (BadZipFile, KeyError) as error:
        raise ValueError('Invalid Lite3 service archive.') from error
    if build is None or build.version == 'unknown':
        raise ValueError('The Lite3 service archive does not match its build manifest.')
    return build


def branch_payload(branch: str, output: Path) -> BuildInfo:
    """Run the selected branch's builder in its own Python process."""
    if not branch or branch.startswith('-'):
        raise ValueError('Use a Git branch name.')
    repository = os.environ.get('LITE3_STUDIO_REPOSITORY') or 'https://github.com/zmjlucas/lite3-studio.git'
    with tempfile.TemporaryDirectory(prefix='lite3-branch-') as directory:
        source = Path(directory) / 'source'
        subprocess.run(['git', 'clone', '--quiet', '--depth', '1', '--branch', branch, '--',
                        repository, str(source)], check=True)
        subprocess.run(['git', '-C', str(source), 'rev-parse', '--verify', 'refs/heads/' + branch],
                       stdout=subprocess.PIPE, check=True)
        if not (source / 'packages/sdk/src/lite3/deployment/payload.py').is_file():
            raise ValueError('The selected branch does not have the Lite3 service builder.')
        subprocess.run([sys.executable, '-I', '-B', '-c',
                        'import sys; from pathlib import Path; root=Path(sys.argv[1]); '
                        'sys.path[:0]=[str(root/p) for p in ("packages/sdk/src","packages/protocol/src")]; '
                        'from lite3.deployment.payload import build_payload; '
                        'build_payload(root, Path(sys.argv[2]))',
                        str(source), str(output.resolve())], check=True)
        return inspect_payload(output)

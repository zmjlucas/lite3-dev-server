"""Read the current selection and available service dependencies on the target."""
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
import sys


def inspect(port, backend, control_mode):
    manifest = Path.home() / 'lite3/current/_build.json'
    unit = Path('/etc/systemd/system/lite3.service')
    missing = [command for command in ('systemctl', 'ss', 'flock') if not shutil.which(command)]
    if sys.version_info < (3, 8):
        missing.append('Python 3.8 or newer')
    for module in ('numpy', 'cv2', 'pyrealsense2') if backend == 'realsense' else ():
        if find_spec(module) is None:
            missing.append(module)
    if control_mode != 'disabled' and find_spec('serial') is None:
        missing.append('pyserial')
    result = {'installed': unit.is_file() or manifest.is_file(), 'missing': missing, 'running': False,
              'selected_build': None, 'build_id': None}
    result['legacy_units'] = [name for name in ('lite3-dev-server.service', 'lite3-camera-server.service')
                              if (unit.parent / name).exists()]
    if manifest.is_file():
        result['selected_build'] = json.loads(manifest.read_text(encoding='utf-8')).get('build_id')
    previous = Path.home() / 'lite3/previous/_build.json'
    if previous.is_file():
        result['previous_build'] = json.loads(previous.read_text(encoding='utf-8')).get('build_id')
    connection = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        connection.request('OPTIONS', '/api/diagnostics')
        with connection.getresponse() as response:
            result.update(running=True, release=response.getheader('X-Lite3-Release'),
                          build_id=response.getheader('X-Lite3-Build'),
                          control_protocol=response.getheader('X-Lite3-Dev-Protocol'),
                          camera_protocol=response.getheader('X-Lite3-Camera-Protocol'))
            if response.status == 200:
                snapshot = json.loads(response.read(1048576))
                result['pid'] = (snapshot.get('runtime') or {}).get('pid')
                result['owner'] = (snapshot.get('control') or {}).get('owner')
    except ConnectionRefusedError:
        pass
    except (OSError, HTTPException, ValueError) as error:
        result['error'] = str(error)
    finally:
        connection.close()
    return result


if __name__ == '__main__':
    print(json.dumps(inspect(int(sys.argv[1]), sys.argv[2], sys.argv[3])))

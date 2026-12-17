"""Check each family against its own HTTP revision before device access."""
from email.message import Message

import pytest

from lite3._compatibility import capabilities, checked_versions
from lite3.protocol.common import (CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION,
                                   PROTOCOL_HEADER, PROTOCOL_VERSION)


@pytest.mark.parametrize('camera', [True, False])
def test_mismatch_disables_only_the_affected_family(camera):
    headers = Message()
    headers[PROTOCOL_HEADER] = PROTOCOL_VERSION
    headers[CAMERA_PROTOCOL_HEADER] = CAMERA_PROTOCOL_VERSION
    headers['X-Lite3-Release'] = '0.14.0'
    incompatible = CAMERA_PROTOCOL_HEADER if camera else PROTOCOL_HEADER
    headers.replace_header(incompatible, '0')
    features = capabilities(headers)
    assert features.control == features.maintenance == camera
    assert features.camera != camera
    with pytest.raises(ValueError, match=incompatible):
        checked_versions(headers, camera=camera)
    assert 'differ' in checked_versions(headers, camera=not camera).warning

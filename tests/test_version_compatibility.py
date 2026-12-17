"""Connection compatibility through the public managed clients."""
import unittest
from email.message import Message
from io import BytesIO
from unittest.mock import patch

import lite3.sdk as sdk


class ManagedVersionTests(unittest.TestCase):
    def test_sync_entry_rejects_incompatible_server_before_hook_or_body(self):
        entered = []
        response = BytesIO(b'{}')
        response.headers = Message()
        response.headers.add_header('X-Lite3-Dev-Protocol', '8')
        with patch('lite3.sdk._client.build_opener') as factory:
            opener = factory.return_value
            opener.open.return_value = response
            client = sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=lambda _: entered.append('hook'))
            with self.assertRaises(sdk.DevClientError):
                with client:
                    entered.append('body')
        self.assertEqual(entered, [])
        opener.open.assert_called_once()
        self.assertIsNone(opener.open.call_args.args[0].data)

    def test_camera_and_upgrade_are_independent_from_control(self):
        from lite3._compatibility import capabilities
        headers = Message()
        headers[sdk.PROTOCOL_HEADER] = '14'
        headers[sdk.CAMERA_PROTOCOL_HEADER] = sdk.CAMERA_PROTOCOL_VERSION
        features = capabilities(headers)
        self.assertTrue(features.camera and features.maintenance)
        self.assertFalse(features.control)
        headers.replace_header(sdk.PROTOCOL_HEADER, sdk.PROTOCOL_VERSION)
        headers.replace_header(sdk.CAMERA_PROTOCOL_HEADER, '2')
        headers['X-Lite3-Release'] = '0.14.0'
        features = capabilities(headers)
        self.assertTrue(features.control and features.maintenance)
        self.assertFalse(features.camera)
        self.assertIn('differ', features.release.warning)

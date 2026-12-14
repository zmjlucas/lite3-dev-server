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

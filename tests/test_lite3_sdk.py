"""Exercise the SDK through its Lite3 namespace."""
import unittest
from unittest.mock import patch

from lite3.sdk.managed.async_client import AsyncManagedClient
from lite3.sdk.records.arm import ObservedArmState
from tests.test_dev_client import Endpoint


class AsyncManagedClientNamespaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_closed_client_rejects_new_observation(self):
        with patch('lite3.sdk._client.build_opener', return_value=Endpoint()):
            async with AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None) as client:
                pass

        with self.assertRaisesRegex(RuntimeError, 'closed'):
            await client.camera_sources()

    async def test_observation_converts_arm_positions_to_public_records(self):
        from lite3.sdk.managed.async_client import AsyncManagedClient
        endpoint = Endpoint()
        endpoint.response = {
            'observed': True,
            'position_deg': {'b': 1, 's': 2, 'e': 3, 'w': 4, 'h': -44.3},
            'moving': False,
            'motion_enabled': True,
            'reason': None,
        }
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None) as client:
                state = await client.get_arm_state()

        self.assertIsInstance(state, ObservedArmState)
        self.assertEqual(state.position_deg.hand, -44.3)
        self.assertEqual(state.position_deg.shoulder, 2)
        self.assertIs(state.moving, False)


class SDKCommandTests(unittest.TestCase):
    def test_module_entry_point_shows_help(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import runpy
        import sys

        output = StringIO()
        with patch.object(sys, 'argv', ['python -m lite3.sdk', '--help']), redirect_stdout(output):
            with self.assertRaises(SystemExit) as exit_status:
                runpy.run_module('lite3.sdk', run_name='__main__')

        self.assertEqual(exit_status.exception.code, 0)
        self.assertIn('usage:', output.getvalue())


class ProtocolResponseTests(unittest.TestCase):
    def test_camera_catalog_validator_rejects_nonboolean_availability(self):
        from lite3.protocol.camera_validation import camera_sources

        catalog = {'sources': [{'id': 'camera-1', 'label': 'Arm', 'device': '/dev/video0',
                               'backend': 'v4l2', 'available': True, 'error': None,
                               'kind': 'arm'}], 'selected': 'camera-1'}
        self.assertEqual(camera_sources(catalog)['sources'][0]['id'], 'camera-1')
        catalog['sources'][0]['available'] = 'yes'
        with self.assertRaises(ValueError):
            camera_sources(catalog)

    def test_control_wire_validation_preserves_elasticity_while_target_is_idle(self):
        from lite3.protocol.control_validation import control_status as validate_control_status
        from tests.test_dev_client import control_status

        reply = control_status()
        reply['arm']['elasticity_operation'] = dict(
            operation_id='mode-1', kind='adaptive_elasticity', enabled=False, phase='stopping',
            reason='stop', writes=0, hold_status='not_needed', stop_verified=False)
        reply['arm']['hardware_operation'] = None

        validated = validate_control_status(reply)
        self.assertEqual(validated['arm']['elasticity_operation']['phase'], 'stopping')
        self.assertIsNone(validated['arm']['hardware_operation'])

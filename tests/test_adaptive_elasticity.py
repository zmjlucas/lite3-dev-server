"""Adaptive elasticity through the real control path and a serial boundary."""
import asyncio
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import AsyncManagedClient, ManagedClient
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import ElasticTransport
from tests.fixtures.http_connection import ControlEndpoint


class AdaptiveElasticityTests(unittest.TestCase):
    def setUp(self):
        self.transport = ElasticTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.service = ControlService(arm_gateway=self.gateway, dog_enabled=False)
        self.endpoint = ControlEndpoint(self.service, self.gateway)
        self.addCleanup(self.service.close)

    def test_managed_clients_apply_both_vendor_modes_before_initial_targets(self):
        with patch('lite3.sdk._client.build_opener', return_value=self.endpoint):
            with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                enabled = robot.run(sdk.SetAdaptiveElasticity(True))

            async def disable():
                async with AsyncManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                    return await robot.run(sdk.SetAdaptiveElasticity(False))

            disabled = asyncio.run(disable())

        self.assertEqual((enabled.phase, disabled.phase), ('commanded_unverified', 'commanded_unverified'))
        self.assertTrue(enabled.operation.enabled)
        self.assertFalse(disabled.operation.enabled)
        self.assertEqual(self.transport.port.writes, [
            {'T': 112, 'mode': 1, 'b': 60, 's': 100, 'e': 35, 'w': 35, 'h': 35},
            {'T': 112, 'mode': 0, 'b': 1000, 's': 1000, 'e': 1000, 'w': 1000, 'h': 1000},
        ])

    def test_failed_mode_write_stops_a_relaxed_sequence(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        with patch('lite3.sdk._client.build_opener', return_value=self.endpoint), \
                patch.object(self.transport.port, 'write', return_value=1):
            with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True), sdk.SetAdaptiveElasticity(False)])
        self.assertEqual(result.status, sdk.SequenceStatus.FAILED, result)
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual([step.phase for step in result.results], ['fault'])
        self.assertIsNone(result.trace[1])
        self.assertTrue(self.gateway.status()['reconnect_required'])
        self.assertFalse(self.service.status()['lease_active'])

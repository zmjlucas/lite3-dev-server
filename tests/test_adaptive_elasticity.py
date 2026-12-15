"""Adaptive elasticity through the real control path and a serial boundary."""
import asyncio
import time
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import _defaults
from lite3.sdk import _public_types as steps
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
                enabled = robot.arm.set_adaptive_elasticity(True)

            async def disable():
                async with AsyncManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                    return await robot.arm.set_adaptive_elasticity(False)

            disabled = asyncio.run(disable())

        self.assertEqual((enabled.phase, disabled.phase), ('commanded_unverified', 'commanded_unverified'))
        self.assertTrue(enabled.operation.enabled)
        self.assertFalse(disabled.operation.enabled)
        self.assertEqual(self.transport.port.writes, [
            {'T': 112, 'mode': 1, 'b': 60, 's': 100, 'e': 35, 'w': 35, 'h': 35},
            {'T': 112, 'mode': 0, 'b': 1000, 's': 1000, 'e': 1000, 'w': 1000, 'h': 1000},
        ])

    def test_late_mode_write_stops_the_sequence_even_if_polling_misses_the_write(self):
        self.addCleanup(_defaults.set_default_strict, _defaults.get_default_strict())
        _defaults.set_default_strict(False)
        start = time.monotonic()

        def clock():
            return start + (.2 if self.transport.port.writes else 0.)

        with patch('lite3.sdk._client.build_opener', return_value=self.endpoint), \
                patch.object(self.gateway, '_clock', clock), \
                ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
            result = robot._run_sequence([steps.SetAdaptiveElasticity(True, timeout=.1),
                                         steps.SetAdaptiveElasticity(False)])

        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
        self.assertEqual(result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
        self.assertEqual(result.trace[0].operation.writes, 1)
        self.assertIsNone(result.trace[1])
        self.assertEqual(len(self.transport.port.writes), 1)
        self.assertFalse(self.service.status()['lease_active'])

    def test_failed_mode_write_stops_a_relaxed_sequence(self):
        self.addCleanup(_defaults.set_default_strict, _defaults.get_default_strict())
        _defaults.set_default_strict(False)
        with patch('lite3.sdk._client.build_opener', return_value=self.endpoint), \
                patch.object(self.transport.port, 'write', return_value=1):
            with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                result = robot._run_sequence([steps.SetAdaptiveElasticity(True), steps.SetAdaptiveElasticity(False)])
        self.assertEqual(result.status, sdk.SequenceStatus.FAILED, result)
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual([step.phase for step in result.results], ['fault'])
        self.assertIsNone(result.trace[1])
        self.assertTrue(self.gateway.status()['reconnect_required'])
        self.assertFalse(self.service.status()['lease_active'])

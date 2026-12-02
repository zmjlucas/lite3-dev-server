"""Simulation target timing and ownership; no device transport is opened."""
import unittest

from src.control import ControlService
from tests.test_control import TestClock


class SimulatedArmActionTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.service = ControlService(environment='dev', simulate=True, clock=self.clock)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'simulation'})['lease']

    def submit(self, **changes):
        body = dict(lease=self.lease, seq=1, targets={'b': 10., 'e': -4.}, duration=1.)
        body.update(changes)
        return self.service.dispatch('arm/action', body)

    def operation(self, operation_id):
        return self.service.dispatch('arm/operation', {'id': operation_id})


    def test_all_stop_paths_freeze_targets_and_keep_terminal_snapshot(self):
        for action in ('arm/stop', 'dog/stop', 'control/estop', 'control/release', 'control/reset',
                       'expired', 'shutdown'):
            with self.subTest(action=action):
                service = ControlService(environment='dev', simulate=True, clock=self.clock)
                self.addCleanup(service.close)
                lease = service.dispatch('control/acquire', {'owner': 'cancellation'})['lease']
                op = service.dispatch('arm/action', dict(lease=lease, seq=1,
                                                       targets={'b': 12., 'h': -6.}, duration=3))['arm']['operation']
                self.clock.now += .5
                service._tick()
                before = service.status()['arm']['position_deg']
                self.assertEqual(before, dict(b=2., s=0., e=0., w=0., h=-1.))
                if action == 'expired':
                    self.clock.now += 3
                elif action == 'shutdown':
                    service.close()
                else:
                    body = ({'lease': lease} if action == 'control/release' else
                            {'revision': service.status()['safety_revision']} if action == 'control/reset' else {})
                    service.dispatch(action, body)
                service._tick()
                stopped = service.status()['arm']['operation']
                self.assertEqual(stopped['phase'], 'cancelled')
                self.assertEqual(stopped['operation_id'], op['operation_id'])
                self.assertEqual(stopped['position_deg'], before)
                self.clock.now += 100
                service._tick()
                self.assertEqual(service.status()['arm']['position_deg'], before)
                self.assertEqual(service.status()['arm']['operation'], stopped)

if __name__ == '__main__':
    unittest.main()

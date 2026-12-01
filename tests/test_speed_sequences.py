"""Exercise SDK batching, real writer and captured startup feedback together."""
import unittest

from src.lite3_dev_server import DogAction, ManagedClient, SetSpeed
from tests.dog_hardware_fixture import hardware_controller


class SpeedSequenceTests(unittest.TestCase):
    def run_mixed(self, level):
        with hardware_controller() as (service, sink, endpoint):
            with ManagedClient('http://127.0.0.1:18080', poll_interval=.01) as robot:
                result = robot.run_sequence([
                    SetSpeed(level), DogAction('forward', duration=.12),
                    DogAction('turn_left', speed=.2, duration=.12),
                    DogAction('backward', duration=.12), SetSpeed('high'),
                    DogAction('forward', duration=.12), SetSpeed('low'),
                ], policy='completed_only', timeout=12)
            self.assertEqual(result.phase, 'completed', result.reason)
            self.assertEqual(len(result.results), 7)
            self.assertEqual(sum(route == 'control/acquire' for route, _ in endpoint.calls), 1)
            self.assertEqual(sum(p[0] == 0x21010202 for p in sink.packets), 1)
            self.assertFalse(service.status()['lease_active'])
            self.assertEqual(service.status()['dog']['speed_level'], 'low')
            batches = [body for route, body in endpoint.calls if route == 'dog/action/sequence']
            self.assertEqual([len(body['actions']) for body in batches], [3, 1])
            self.assertNotIn('speed', batches[0]['actions'][0])
            # Reconstruct wire state: every movement must use its intended mode,
            # and every mode/gait switch must follow zeros on both channels.
            axes = {c: 0 for c in (0x140, 0x141, 0x145, 0x21010130, 0x21010131, 0x21010135)}
            mode = None
            runs = []
            active = None
            for code, amount, at, basic, gait in sink.packets:
                if code in (0x21010C02, 0x21010C03, 0x21010300, 0x21010307, 0x21010303):
                    self.assertFalse(any(axes.values()), hex(code))
                    if code in (0x21010C02, 0x21010C03):
                        mode = code
                if code not in axes:
                    continue
                axes[code] = amount
                if amount:
                    self.assertEqual(basic, 6)
                    self.assertEqual(mode, 0x21010C02 if code == 0x21010130 else 0x21010C03)
                    self.assertEqual(gait, (0 if code == 0x141 else
                                            5 if len(runs) - (active is not None) >= 3 else {'low': 0, 'medium': 4}[level]))
                    key = (code, amount)
                    if active is None:
                        runs.append([key, at, None])
                        active = key
                    self.assertEqual(key, active)
                elif active is not None and code == active[0]:
                    runs[-1][2] = at
                    active = None
            self.assertEqual([r[0] for r in runs], [(0x21010130, 32767), (0x141, -.2),
                                                   (0x21010130, -32767), (0x21010130, 32767)])
            for _, start, end in runs:
                self.assertIsNotNone(end)
                self.assertGreaterEqual(end - start, .115)
            self.assertFalse(any(axes.values()))

    def test_medium_translation_turn_and_gear_change(self):
        self.run_mixed('medium')

    def test_low_manual_to_autonomous_requires_mode_switch(self):
        self.run_mixed('low')

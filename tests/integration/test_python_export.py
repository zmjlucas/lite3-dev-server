"""Compare both exported programs at the SDK and control transport boundaries."""
import ast
from contextlib import nullcontext
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.sdk import Deg, ExecutionSettings, Robot, Rad
from lite3.sdk import Sequence, export_python
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import FakeTransport
from tests.fixtures.http_connection import ControlEndpoint
from tests.integration.test_sequence_files import Capture


TARGET = 'http://127.0.0.1:8080'


class PythonExportTests(unittest.IsolatedAsyncioTestCase):
    def programs(self, sequence, **options):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'review.py'
            companion = path.with_suffix('.sequence.json')
            companion.write_text(sequence.dumps(), encoding='utf-8')
            for mode in ('readable', 'loader'):
                source = export_python(sequence, target=TARGET, mode=mode, companion=companion.name, **options)
                ast.parse(source)
                path.write_text(source, encoding='utf-8')
                with patch('lite3.sdk._client.build_opener') as transport:
                    program = runpy.run_path(str(path))
                    transport.assert_not_called()
                yield mode, program

    async def test_readable_and_loader_preserve_grouping_pose_wait_and_confirmation(self):
        sequence = Sequence(constraints={'max_speed': .2})
        sequence.save_pose('Ready "1"', base=Deg(20))
        sequence.move_to_pose('Ready "1"', speed=Deg(45))
        sequence.arm.jog(elbow=Rad(.1), tolerance=Rad(.05))
        sequence.wait(1)
        sequence.checkpoint("Check gripper\nContinue?")
        with sequence.continuous('turn'):
            sequence.dog.move_forward(duration=.25)
            sequence.dog.turn_left()
        expected = Capture()
        runner = sequence.runner(expected)
        paused = await runner.run()
        before = list(expected.calls)
        runner.confirm()
        done = await runner.run()
        for mode, program in self.programs(sequence):
            with self.subTest(mode=mode):
                for answer, result, log in ((None, paused, before), ('yes', done, expected.calls)):
                    actual = Capture()
                    robot = SimpleNamespace(control=lambda **kwargs: nullcontext(actual))
                    with patch('sys.stdin.isatty', return_value=answer is not None), \
                         patch('builtins.input', return_value=answer):
                        observed = await program['run'](robot)
                    self.assertEqual(observed, result)
                    self.assertEqual(actual.calls, log)

    async def test_exported_programs_apply_saved_limits_before_motion(self):
        sequence = Sequence(constraints={'max_speed': .05})
        sequence.arm.move_to(elbow=Deg(20))
        sequence.arm.jog(elbow=Deg(2), speed=Deg(180), acceleration=Deg(100000))
        sequence.dog.move_forward(speed=.1)
        sequence.dog.turn_right()
        for mode, program in self.programs(sequence):
            with self.subTest(mode=mode):
                gateway = ArmMotionGateway('/dev/testR5', transport=FakeTransport())
                service = ControlService(dog_enabled=False, arm_gateway=gateway)
                self.addCleanup(service.close)
                endpoint = ControlEndpoint(service, gateway)
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    async with Robot(TARGET, poll_interval=.001) as robot:
                        result = await program['run'](robot)
                self.assertEqual(result.phase, 'blocked', result)
                self.assertEqual([entry.phase if entry else None for entry in result.trace],
                                 ['completed', 'completed', 'fault', None])
                self.assertEqual(len(endpoint.bodies('arm/action')), 1)
                self.assertEqual(len(endpoint.bodies('arm/jog')), 1)
                self.assertEqual(endpoint.bodies('dog/action'), [])
                self.assertFalse(service.status()['lease_active'])

    async def test_export_preserves_session_settings_and_stricter_profile_constraints(self):
        sequence = Sequence(constraints={'max_speed': .2})
        sequence.wait(.1)
        settings = ExecutionSettings(False, Rad(.01), 25, {'max_speed': .1})
        for mode, program in self.programs(sequence, settings=settings):
            with self.subTest(mode=mode):
                options = {}

                def control(**kwargs):
                    options.update(kwargs)
                    return nullcontext(Capture())

                await program['run'](SimpleNamespace(control=control))
                self.assertEqual(options, dict(strict=False, tolerance=Rad(.01), completion_frequency=25))
                self.assertEqual(program['build']().constraints, {'max_speed': .1})

    def test_export_rejects_secrets_and_nonlocal_companions(self):
        with self.assertRaises(ValueError):
            export_python(Sequence(), target='http://user:secret@192.168.1.103:8080')
        for name in ('../sample.json', 'C:\\robot\\sample.json'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                export_python(Sequence(), target=TARGET, mode='loader', companion=name)

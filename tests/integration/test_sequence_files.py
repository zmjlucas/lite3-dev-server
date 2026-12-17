"""Exercise file validation, execution boundaries and trace retention."""
import asyncio
from contextlib import nullcontext
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from lite3.sdk import ActionResult, Robot, Deg, Rad, SequenceResult, SequenceStatus, VerificationError
from lite3.sdk.devices import ArmCommands, DogCommands
from lite3.sdk import Sequence
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import FakeTransport
from tests.fixtures.http_connection import ControlEndpoint


class Capture:
    """Record calls at the session boundary using the public device validators."""

    def __init__(self):
        self.calls = []
        self.dog = DogCommands(self.submit)
        self.arm = ArmCommands(self.submit)

    async def submit(self, method, args):
        self.calls.append((method, args))
        return ActionResult('completed', action_id=str(len(self.calls)))

    def check_requirements(self, constraints):
        self.calls.append(('check', constraints))
        return nullcontext

    def wait(self, seconds):
        return self.submit('wait', {'seconds': seconds})

    async def continuous(self, steps):
        self.calls.append(('continuous', steps))
        return SequenceResult(SequenceStatus.FINISHED, tuple(ActionResult('completed') for _ in steps))


class SequenceFileTests(unittest.IsolatedAsyncioTestCase):
    async def test_standalone_pose_wait_and_profile_round_trip_is_passive(self):
        with tempfile.TemporaryDirectory() as directory, patch('lite3.sdk._client.build_opener') as transport:
            sequence = Sequence(constraints={'stand_up': {'elbow': 45}, 'max_speed': .2})
            sequence.save_pose('raised', shoulder=Deg(-30), elbow=Deg(45))
            sequence.move_to_pose('raised', speed=Deg(10))
            sequence.wait(.2)
            sequence.checkpoint('Check the grip')
            sequence.dog.move_forward(duration=.25)
            sequence.dog.move_left(speed=.15)
            path = Path(directory) / 'grip.sequence.json'
            await sequence.save(path)
            moved = path.with_name('moved')
            moved.mkdir()
            loaded = await Sequence.load(path.rename(moved / path.name))
            self.assertEqual(loaded.to_dict(), sequence.to_dict())
            self.assertEqual(loaded.to_dict()['poses']['raised']['elbow'], {'unit': 'deg', 'value': 45})
            self.assertEqual(loaded.steps[3].args['speed'], .1)
            self.assertEqual(loaded.steps[3].args['timeout'], 30.)
            transport.assert_not_called()
        owner = Capture()
        runner = loaded.runner(owner)
        paused = await runner.run()
        self.assertEqual(paused.phase, 'checkpoint')
        self.assertEqual(paused.trace[2:], (None, None, None))
        self.assertEqual(owner.calls[0], ('check', sequence.constraints))
        self.assertEqual(owner.calls[1][1]['shoulder'], Deg(-30))
        self.assertEqual(await runner.run(), paused)
        runner.confirm()
        self.assertEqual((await runner.run()).phase, 'completed')
        self.assertEqual([call[0] for call in owner.calls],
                         ['check', 'arm.move_to', 'wait', 'dog.move_forward', 'dog.move_left'])

    async def test_grouping_and_step_boundaries(self):
        sequence = Sequence()
        sequence.dog.stand_up()
        with sequence.continuous('corner'):
            sequence.dog.move_forward()
            sequence.dog.turn_left()
        sequence.wait(1)
        automatic = Capture()
        self.assertEqual((await sequence.execute(automatic)).phase, 'completed')
        self.assertEqual([name for name, _ in automatic.calls], ['check', 'dog.stand_up', 'continuous', 'wait'])
        stepping = Capture()
        runner = sequence.runner(stepping)
        for _ in sequence.steps:
            await runner.step()
        self.assertEqual(runner.result.phase, 'completed')
        self.assertEqual(stepping.calls[2:4], automatic.calls[2][1])
        self.assertEqual(stepping.calls[4], automatic.calls[3])

    async def test_pause_takes_effect_after_current_instruction(self):
        sequence = Sequence()
        sequence.wait(1)
        sequence.wait(2)
        control = Capture()
        runner = sequence.runner(control)
        original = control.wait

        def wait(seconds):
            runner.pause()
            return original(seconds)

        control.wait = wait
        result = await runner.run()
        self.assertEqual((result.phase, result.next_index), ('paused', 1))
        self.assertIsNone(result.trace[1])
        self.assertEqual((await runner.run()).phase, 'completed')

    async def test_preparation_block_and_partial_delivery_keep_trace_slots(self):
        sequence = Sequence(constraints={'max_speed': .2})
        sequence.arm.jog(wrist=Deg(2))
        sequence.wait(1)
        control = Capture()
        with patch.object(control, 'check_requirements', side_effect=ValueError('Active target conflicts')):
            refusal = await sequence.execute(control)
        self.assertEqual(refusal.phase, 'blocked')
        self.assertIsNone(refusal.trace[0].action_id)
        self.assertIsNone(refusal.trace[1])
        self.assertEqual(control.calls, [])
        delivered = ActionResult('failed', action_id='arm-42', reason='Target outside tolerance')
        with patch.object(control.arm, 'jog', side_effect=VerificationError('Verify arm', delivered)):
            runner = sequence.runner(control)
            failed = await runner.run()
            self.assertEqual(failed.trace, (delivered, None))
            self.assertEqual(await runner.run(), failed)

    def test_async_cancellation_blocks_resubmission(self):
        async def exercise():
            control = Capture()
            started = asyncio.Event()

            async def pending(seconds):
                started.set()
                await asyncio.Event().wait()

            control.wait = pending
            sequence = Sequence()
            sequence.wait(1)
            sequence.wait(2)
            runner = sequence.runner(control)
            task = asyncio.create_task(runner.run())
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(runner.result.phase, 'cancelled')
            self.assertIsNone(runner.result.trace[1])
            self.assertEqual(await runner.run(), runner.result)

        asyncio.run(exercise())

    def test_cancel_wait_keeps_the_submitted_arm_step_until_reconciliation(self):
        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        service = ControlService(dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service, gateway)

        async def exercise():
            async with Robot('http://127.0.0.1:8080', startup_hook=None, poll_interval=.001) as robot:
                sequence = robot.sequence()
                sequence.arm.move_to(elbow=Deg(45))
                sequence.checkpoint('Confirm the elbow position')
                async with robot.control() as control:
                    runner = sequence.runner(control)
                    running = asyncio.create_task(runner.run())
                    try:
                        self.assertTrue(await asyncio.get_running_loop().run_in_executor(
                            None, transport.read_entered.wait, .5))
                        control.cancel_wait()
                        pending = await running
                        self.assertEqual(pending.phase, 'pending', pending)
                        self.assertEqual(await runner.run(), pending)
                        self.assertTrue(service.snapshot()['lease_active'])
                    finally:
                        transport.read_release.set()
                    observed = await runner.reconcile()
                    self.assertEqual(observed.phase, 'paused', observed)
                    self.assertIsNotNone(observed.trace[0].action_id)
                    self.assertIsNone(observed.trace[1])
                    self.assertEqual((await runner.run()).phase, 'checkpoint')
                    self.assertEqual(len(endpoint.bodies('arm/action')), 1)

        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            asyncio.run(exercise())

    def test_invalid_file_explains_the_offending_instruction(self):
        sequence = Sequence()
        sequence.arm.move_to(elbow=Rad(.5), tolerance=Rad(.1))
        valid = sequence.to_dict()
        self.assertEqual(Sequence.from_dict(valid).steps[0].args['elbow'], Rad(.5))
        for change in ({'method': 'arm.reconnect'}, {'method': 'dog.__dict__'},
                       {'args': {'s': {'value': 45, 'unit': 'deg'}}},
                       {'args': {'elbow': {'value': 90, 'unit': 'turn'}}},
                       {'args': {'elbow': {'value': float('nan'), 'unit': 'deg'}}},
                       {'method': 'dog.set_autonomous', 'args': {'enabled': 1}},
                       {'pose': 'missing'}, {'group': 'bad'}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'Step 1'):
                Sequence.from_dict(dict(valid, steps=[dict(valid['steps'][0], **change)]))
        for change in ({'version': 99}, {'constraints': {'password': 'invalid'}},
                       {'constraints': {'max_duration': float('inf')}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Sequence.from_dict(dict(valid, **change))

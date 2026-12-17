"""Exercise the SDK in isolation. Replace connection and execution boundaries only."""
import asyncio
from threading import Condition, Event, get_ident
from unittest.mock import Mock, patch

import pytest

from lite3.sdk import (
    ActionResult, CameraFrame, CleanupError, ControlBusyError, Deg, Profile, Recording,
    Robot, Sequence, WaitCancelled, export_python,
)


@pytest.mark.asyncio
async def test_profile_connection_stays_off_the_loop_and_closes_on_failed_startup():
    loop_thread = get_ident()
    connection = Mock(url="http://127.0.0.1:8080")
    threads = []

    def connect(profile, *, password):
        threads.append(get_ident())
        return connection

    async def fail(robot):
        assert get_ident() == loop_thread
        assert robot.constraints["max_speed"] == 0.1
        raise LookupError("Missing camera")

    profile = Profile(name="lab", constraints={"max_speed": 0.1})
    with patch("lite3.sdk.managed.robot.load_profile", return_value=profile) as load, \
            patch("lite3.sdk.managed.robot.Connection.open", side_effect=connect) as opening, \
            patch("lite3.sdk.managed.robot.Engine._check_compatibility") as identity:
        client = Robot.from_profile("lab", startup_hook=fail)
        load.assert_not_called()
        opening.assert_not_called()
        with pytest.raises(LookupError, match="Missing camera"):
            async with client:
                pytest.fail("Startup should have failed")
    identity.assert_called_once()
    opening.assert_called_once_with(profile, password=None)
    assert threads[0] != loop_thread
    connection.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_reads_use_the_owning_loop_and_closed_client_rejects_work():
    robot = Robot("http://127.0.0.1:8080")
    frame = CameraFrame(b"image", "arm", "camera")
    with patch("lite3.sdk.managed.robot.Engine._check_compatibility"), \
            patch("lite3.sdk.managed.robot.Engine.get_camera_frame", return_value=frame) as read:
        async with robot:
            with pytest.raises(RuntimeError, match="event loop"):
                await asyncio.to_thread(asyncio.run, robot.camera.frame("arm"))
            read.assert_not_called()
            assert await anext(robot.camera.stream("arm")) == frame
        with pytest.raises(RuntimeError, match="Open the robot"):
            await robot.camera.frame("arm")
        read.assert_called_once()


@pytest.fixture
def operation():
    """Hold one submission until a test or an SDK cancellation releases it."""
    started = Event()
    finish = Event()

    def wait_for_reply():
        started.set()
        if not finish.wait(3):
            raise TimeoutError("No release signal")
        return ActionResult("completed", action_id="first")

    with patch("lite3.sdk.managed.robot.Engine") as constructor:
        engine = constructor.return_value
        engine._condition = Condition()
        engine._holding.lease.error = None
        engine._reserve.return_value.run_action.side_effect = wait_for_reply
        engine.cancel.side_effect = finish.set
        engine._set_holding.return_value = ActionResult("completed")
        try:
            yield started, finish, engine
        finally:
            finish.set()


@pytest.mark.asyncio
async def test_task_cancellation_propagates_release_failure_and_ends_control(operation):
    started, _, engine = operation
    failure = CleanupError("Lost release reply", ActionResult("unknown"))
    engine._set_holding.side_effect = [ActionResult("completed"), failure]
    async with Robot("http://127.0.0.1:8080") as robot, robot.control() as control:
        task = asyncio.create_task(control.wait(1))
        assert await asyncio.to_thread(started.wait, 1)
        with pytest.raises(ControlBusyError):
            await control.wait(1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError) as error:
            await task
        assert error.value.__cause__ is failure
        assert not control.active
    engine._reserve.assert_called_once()
    assert [call.args for call in engine._set_holding.call_args_list] == [(True,), (False,)]


@pytest.mark.asyncio
async def test_wait_cancellation_preserves_single_recorded_step_and_lease(operation, tmp_path):
    started, finish, engine = operation
    async with Robot("http://127.0.0.1:8080") as robot:
        async with robot.record("wait", "events", directory=tmp_path) as recorder:
            await recorder.bookmark("Ready")
            async with robot.control() as control:
                # Force the worker to start before submit() returns its Future.
                pool = control._control._pool
                submit = pool.submit
                resume = Event()

                def submit_and_hold(*args):
                    future = submit(*args)
                    assert resume.wait(2)
                    return future

                with patch.object(pool, "submit", side_effect=submit_and_hold):
                    task = asyncio.create_task(control.wait(1))
                    try:
                        assert await asyncio.to_thread(started.wait, 1)
                        control.cancel_wait()
                    finally:
                        resume.set()
                    with pytest.raises(WaitCancelled):
                        await task
                with pytest.raises(ControlBusyError):
                    await control.wait(1)
                finish.set()
                result = await control.pending_result()
                assert control.active
    engine._reserve.assert_called_once()
    saved = await Recording.open(recorder.path)
    assert saved.bookmarks[0]["label"] == "Ready"
    assert [item["result"]["action_id"] for item in saved.steps] == [result.action_id]
    assert any(event["type"] == "cancel_wait" for event in saved.events)


@pytest.mark.asyncio
async def test_sequence_reconciliation_keeps_a_checkpoint_and_preserves_the_trace(operation):
    started, finish, engine = operation
    plan = Sequence()
    plan.wait(1)
    plan.checkpoint("Confirm")
    async with Robot("http://127.0.0.1:8080") as robot, robot.control() as control:
        runner = plan.runner(control)
        task = asyncio.create_task(runner.run())
        assert await asyncio.to_thread(started.wait, 1)
        control.cancel_wait()
        assert (await task).phase == "pending"
        finish.set()
        recovered = await runner.reconcile()
        assert recovered.phase == "paused"
        assert recovered.trace[0].action_id == "first"
        assert recovered.trace[1] is None
        assert (await runner.run()).phase == "checkpoint"
        assert runner.confirm().phase == "completed"
    engine._reserve.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["readable", "loader"])
async def test_local_build_and_export_keep_poses_and_groups_without_connecting(mode, tmp_path):
    plan = Sequence(constraints={"max_speed": 0.1})
    plan.save_pose("ready", elbow=Deg(30))
    plan.move_to_pose("ready")
    plan.checkpoint("Clear the path")
    with plan.continuous("walk"):
        plan.dog.move_forward(duration=0.25)
        plan.dog.move_left(duration=0.25)
    program = export_python(plan, target="http://127.0.0.1:8080", mode=mode)
    namespace = {"__name__": "exported", "__file__": str(tmp_path / "walk.py")}
    with patch("lite3.sdk.managed.robot.Connection.open") as connect:
        exec(compile(program, namespace["__file__"], "exec"), namespace)
        await plan.save(tmp_path / "sequence.json")
        rebuilt = await asyncio.to_thread(namespace["build"])
        assert rebuilt.steps == plan.steps
        assert rebuilt.poses == plan.poses
        assert rebuilt.constraints == plan.constraints
        connect.assert_not_called()

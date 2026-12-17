"""Check a typed consumer of the installed SDK outside the source tree."""
from lite3.sdk import (
    ActionResult, ArmStatus, CameraFrame, ControlStatus, Deg, Diagnostics, DogStatus,
    Rad, Robot, RunResult, Sequence, SpeakerStatus,
)


async def observe(robot: Robot) -> ControlStatus:
    _dog: DogStatus = await robot.dog.status()
    _arm: ArmStatus = await robot.arm.status()
    _speaker: SpeakerStatus = await robot.speaker.status()
    _diagnostics: Diagnostics = await robot.diagnose()
    image: CameraFrame = await robot.camera.frame('depth')
    if image.depth:
        image.depth.distance_m(0, 0)
    return await robot.status()


async def operate(robot: Robot) -> ActionResult:
    async with robot.control(tolerance=Deg(3)) as control:
        await control.dog.stand_up()
        await control.dog.move_left(speed=.1, duration=.5)
        await control.arm.move_to(base=Rad(0))
        return await control.arm.jog(elbow=Deg(1))


async def execute(robot: Robot, steps: Sequence) -> RunResult:
    async with robot.control(strict=True) as control:
        return await steps.execute(control)

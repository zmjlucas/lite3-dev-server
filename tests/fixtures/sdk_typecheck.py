"""Check an installed SDK from outside the source tree."""
from lite3.sdk import (ActionResult, ArmStatus, AsyncManagedClient, CameraFrame, ControlStatus,
                       Deg, DogStatus, ManagedClient, Rad, SpeakerStatus)


def observe(robot: ManagedClient) -> ControlStatus:
    dog: DogStatus = robot.dog.status()
    arm: ArmStatus = robot.arm.status()
    speaker: SpeakerStatus = robot.speaker.status()
    image: CameraFrame = robot.camera.frame('depth')
    if image.depth:
        image.depth.distance_m(0, 0)
    return robot.status()


def operate(robot: ManagedClient) -> ActionResult:
    with robot.control(tolerance=Deg(3)) as control:
        control.dog.stand_up()
        control.dog.move_left(speed=.1, duration=.5)
        control.arm.move_to(base=Rad(0))
        return control.arm.jog(elbow=Deg(1))


async def execute(robot: AsyncManagedClient) -> ActionResult:
    dog: DogStatus = await robot.dog.status()
    image: CameraFrame = await robot.camera.frame('arm')
    async with robot.control(strict=True) as control:
        await control.dog.stand_up()
        await control.dog.move_forward(speed=.1, duration=.5)
        return await control.arm.move_to(shoulder=Deg(-60), elbow=Deg(45))

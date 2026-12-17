import asyncio

from lite3.sdk import Profile, Robot, save_profile


async def report(robot: Robot) -> None:
    check = await robot.diagnose()
    print("Service version", check.compatibility.release.server)
    if check.status:
        print("Control mode", check.status.mode)
    if check.cameras:
        print("Cameras", [item.id for item in check.cameras.sources])
    if check.camera_error:
        print("Camera error", check.camera_error)


async def main() -> None:
    lab = Profile(name="lab", host="192.168.1.103", direct=True,
                  constraints={"max_speed": 0.15, "max_duration": 1.0})
    await asyncio.to_thread(save_profile, lab)
    async with Robot.from_profile("lab", startup_hook=report) as robot:
        print("Control available", robot.compatibility.control)


if __name__ == "__main__":
    asyncio.run(main())

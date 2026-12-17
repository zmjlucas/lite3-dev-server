import asyncio

from lite3.sdk import Robot, preview


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        dog, arm, speaker = await asyncio.gather(
            robot.dog.status(), robot.arm.status(), robot.speaker.status()
        )
        print("Dog", dog.feedback.posture, dog.feedback.age_s, dog.feedback.reason)
        print("Speaker", speaker.enabled, speaker.age_s)
        sample = arm.cached_feedback
        if sample and sample.fresh:
            print("Angles in degrees", sample.position_deg)
            measured = {"elbow": sample.position_deg.elbow}
            command = preview("jog elbow+2", reference={}, measured=measured)
            print("Elbow preview", command.blocked or command.target)
        else:
            print("No recent arm sample", arm.reason)


if __name__ == "__main__":
    asyncio.run(main())

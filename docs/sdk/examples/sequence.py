import asyncio
from pathlib import Path

from lite3.sdk import Robot, RunResult, Sequence, export_python


def build() -> Sequence:
    plan = Sequence(constraints={"max_speed": 0.1, "max_duration": 1.0})
    plan.checkpoint("Check the standing dog and clear the path ahead and to the left.")
    with plan.continuous("approach"):
        plan.dog.move_forward(speed=0.1, duration=0.5)
        plan.dog.move_left(speed=0.1, duration=0.5)
    plan.wait(1.0)
    return plan


async def run(robot: Robot) -> RunResult:
    async with robot.control() as control:
        runner = build().runner(control)
        result = await runner.run()
        if result.phase == "checkpoint":
            print(result.reason)
            answer = await asyncio.to_thread(input, "Execute the reviewed moves? [yes/no] ")
            if answer.strip().lower() == "yes":
                runner.confirm()
                result = await runner.run()
        return result


async def main() -> None:
    plan = build()
    await plan.save("approach.json")
    checked = await Sequence.load("approach.json")
    print([step.method for step in checked.steps])
    program = export_python(checked, target="http://192.168.1.103:8080",
                            mode="loader", companion="approach.json")
    await asyncio.to_thread(Path("approach.py").write_text, program, encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

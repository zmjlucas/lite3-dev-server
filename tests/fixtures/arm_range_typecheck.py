"""Inputs checked by the optional mypy range plugin."""
from math import pi
from lite3.sdk import ArmTargets, Deg, Control, Rad, validate_arm_jog


async def check(robot: Control, dynamic: float) -> None:
    ArmTargets(base=Deg(180), shoulder=Rad(-pi / 2), elbow=Deg(90), wrist=Deg(-90), hand=Deg(45))
    await robot.arm.move_to(base=Rad(0), speed=Rad(pi))
    await robot.arm.jog(elbow=Deg(1), speed=Deg(1))
    ArmTargets(base=Deg(dynamic))
    ArmTargets(base=Deg(181 - (9007199254740993 - 9007199254740992)))
    ArmTargets(base=Deg(9007199254740993 - 9007199254740992 + 180))  # range-error
    ArmTargets(base=Deg(181))  # range-error
    ArmTargets(shoulder=Deg(-91))  # range-error
    ArmTargets(hand=Rad(1))  # range-error
    await robot.arm.move_to(base=Deg(0), speed=Deg(361))  # range-error
    await robot.arm.move_to(base=Deg(0), speed=Deg(0))  # range-error
    await robot.arm.move_to(base=Rad(0), speed=Rad(2 * pi))  # range-error
    await robot.arm.jog(elbow=Rad(1), speed=Rad(0))  # range-error
    await robot.arm.jog(elbow=Deg(1), speed=Deg(360))  # range-error
    await robot.arm.jog(elbow=Deg(1), speed=Rad(-0.1))  # range-error
    await robot.arm.move_to(base=Deg(0), speed=Deg(361))  # range-error
    await robot.arm.move_to(base=Deg(0), speed=Deg(360))  # range-error
    await robot.arm.jog(elbow=Deg(1), speed=Deg(0))  # range-error
    await robot.arm.jog(elbow=Deg(1), speed=Rad(7))  # range-error
    validate_arm_jog('elbow', 1, speed=0)  # range-error
    validate_arm_jog('elbow', 1, speed=360)  # range-error
    validate_arm_jog('elbow', 1, speed=361)  # range-error
    ArmTargets(base=10)  # type-error
    # Overflow in a literal expression must not crash mypy.
    ArmTargets(base=Deg(1000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000 + 1.0))

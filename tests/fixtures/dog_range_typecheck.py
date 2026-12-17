"""Inputs checked by the optional mypy dog speed range plugin."""
from math import pi
from typing import Final, Literal

from lite3.sdk import (Control, DogActionName, VelocityParameters,
                       validate_dog_action, validate_velocity)

TURN_LEFT: Final = 'turn_left'
MOVE_LEFT: Final = 'move_left'


async def check(robot: Control, name: DogActionName, turn: Literal['turn_right'],
          either_turn: Literal['turn_left', 'turn_right'], dynamic: float,
          lateral: Literal['move_left', 'move_right'], flag: bool) -> None:
    validate_dog_action('move_forward')
    validate_dog_action('move_forward', 0)
    validate_dog_action('move_backward', speed=1.0)
    validate_dog_action('move_left', speed=.5)
    validate_dog_action('move_right', 0)
    validate_dog_action(lateral, speed=.5)
    validate_dog_action('move_left', speed=.501)  # range-error m/s
    validate_dog_action('move_right', -.1)  # range-error m/s
    validate_dog_action(MOVE_LEFT, .51)  # range-error m/s
    validate_dog_action(lateral, speed=.51)  # range-error m/s
    validate_dog_action('move_left', True)  # bool-error
    validate_dog_action('turn_left', .3)
    validate_dog_action(name='turn_right', speed=0)
    validate_dog_action(name, speed=.8)
    validate_dog_action('turn_left', dynamic)
    validate_dog_action(TURN_LEFT, .3)
    validate_dog_action(turn, .3)
    validate_dog_action(either_turn, .3)
    validate_dog_action('move_backward', speed=None)
    validate_dog_action('move_forward', 1.1)  # range-error m/s
    validate_dog_action('move_backward', speed=-.01)  # range-error
    validate_dog_action('turn_left', .31)  # range-error rad/s
    validate_dog_action(name='turn_right', speed=-.01)  # range-error
    validate_dog_action(name, speed=1.01)  # range-error
    validate_dog_action(TURN_LEFT, .31)  # range-error
    validate_dog_action(turn, .31)  # range-error
    validate_dog_action(either_turn, .31)  # range-error
    validate_dog_action('move_forward', True)  # bool-error
    validate_dog_action('turn_left', flag)  # bool-error

    validate_dog_action('move_forward', 1.0)
    validate_dog_action('move_backward', speed=0)
    validate_dog_action('move_left', .5)
    validate_dog_action('move_right', .51)  # range-error m/s
    validate_dog_action('turn_right', .3)
    validate_dog_action(name, speed=.9)
    validate_dog_action('turn_left', dynamic)
    validate_dog_action('move_forward', -1)  # range-error
    validate_dog_action(name='move_backward', speed=2)  # range-error
    validate_dog_action('turn_left', speed=.31)  # range-error
    validate_dog_action(name='turn_right', speed=-.01)  # range-error
    validate_dog_action('move_forward', False)  # bool-error

    validate_dog_action('move_forward', 1.0)
    validate_dog_action(name='move_backward', speed=0)
    validate_dog_action('move_left', .5)
    validate_dog_action('move_right', .5 + .01)  # range-error m/s
    validate_dog_action('turn_left', .3)
    validate_dog_action(name, speed=.9)
    validate_dog_action('turn_right', dynamic)
    validate_dog_action('move_forward', 1.01)  # range-error
    validate_dog_action(name='move_backward', speed=-.01)  # range-error
    validate_dog_action('turn_left', speed=pi / 4)  # range-error
    validate_dog_action(name='turn_right', speed=-.01)  # range-error
    validate_dog_action('turn_left', True)  # bool-error

    await robot.dog.move_forward(speed=0)
    await robot.dog.move_forward(duration=.5, speed=1)
    await robot.dog.move_backward(speed=dynamic)
    await robot.dog.move_backward(speed=1)
    await robot.dog.move_forward(speed=-.01)  # range-error
    await robot.dog.move_forward(speed=1.01)  # range-error
    await robot.dog.move_backward(speed=-.01)  # range-error
    await robot.dog.move_backward(speed=1.01)  # range-error
    await robot.dog.move_forward(speed=True)  # bool-error
    await robot.dog.move_backward(speed=flag)  # bool-error
    await robot.dog.move_left(speed=.5)
    await robot.dog.move_right(duration=1, speed=0)
    await robot.dog.move_left(speed=.51)  # range-error m/s
    await robot.dog.move_right(speed=-.1)  # range-error m/s
    await robot.dog.move_right(speed=flag)  # bool-error

    await robot.dog.turn_left(speed=0)
    await robot.dog.turn_left(speed=.3)
    await robot.dog.turn_right(speed=dynamic)
    await robot.dog.turn_right(speed=.3)
    await robot.dog.turn_left(speed=-.01)  # range-error
    await robot.dog.turn_left(speed=.31)  # range-error
    await robot.dog.turn_right(speed=-.01)  # range-error
    await robot.dog.turn_right(speed=.31)  # range-error
    await robot.dog.turn_left(speed=False)  # bool-error
    await robot.dog.turn_right(speed=True)  # bool-error

    VelocityParameters(-1)
    VelocityParameters(vx=1)
    VelocityParameters(vx=dynamic)
    VelocityParameters(vx=2 - 1)
    VelocityParameters(-1.01)  # range-error m/s
    VelocityParameters(vx=1.01)  # range-error
    VelocityParameters(vx=pi - 2)  # range-error
    VelocityParameters(False)  # bool-error
    VelocityParameters(vx=flag)  # bool-error
    VelocityParameters(vy=.5, yaw=-.3)
    VelocityParameters(vy=-.51)  # range-error m/s
    VelocityParameters(yaw=.31)  # range-error rad/s
    VelocityParameters(vy=flag)  # bool-error

    validate_velocity(-1)
    validate_velocity(vx=1)
    validate_velocity(vx=dynamic)
    validate_velocity(-1.01)  # range-error
    validate_velocity(vx=1.01)  # range-error
    validate_velocity(True)  # bool-error
    validate_velocity(0, -.5, .3)
    validate_velocity(0, .51, .3)  # range-error m/s
    validate_velocity(yaw=-.31)  # range-error rad/s
    validate_velocity(yaw=False)  # bool-error

    await robot.dog.velocity(vx=-1)
    await robot.dog.velocity(vx=1)
    await robot.dog.velocity(vx=dynamic)
    await robot.dog.velocity(vx=-1.01)  # range-error
    await robot.dog.velocity(vx=1.01)  # range-error
    await robot.dog.velocity(vx=False)  # bool-error
    await robot.dog.velocity(vy=-.5, yaw=.3)
    await robot.dog.velocity(vy=dynamic, yaw=dynamic)
    await robot.dog.velocity(vy=.51)  # range-error m/s
    await robot.dog.velocity(yaw=pi / 4)  # range-error rad/s
    await robot.dog.velocity(vy=True)  # bool-error
    await robot.dog.velocity(yaw=flag)  # bool-error

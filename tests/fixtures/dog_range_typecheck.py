"""Inputs checked by the optional mypy dog speed range plugin."""
from math import pi
from typing import Final, Literal

from lite3.sdk import (DevClient, DogAction, DogActionName, VelocityParameters,
                       validate_dog_action, validate_velocity)

TURN_LEFT: Final = 'turn_left'
MOVE_LEFT: Final = 'move_left'


def check(robot: DevClient, name: DogActionName, turn: Literal['turn_right'],
          either_turn: Literal['turn_left', 'turn_right'], dynamic: float,
          lateral: Literal['move_left', 'move_right'], flag: bool) -> None:
    DogAction('move_forward')
    DogAction('move_forward', 0)
    DogAction('move_backward', speed=1.0)
    DogAction('move_left', speed=.5)
    DogAction('move_right', 0)
    DogAction(lateral, speed=.5)
    DogAction('move_left', speed=.501)  # range-error m/s
    DogAction('move_right', -.1)  # range-error m/s
    DogAction(MOVE_LEFT, .51)  # range-error m/s
    DogAction(lateral, speed=.51)  # range-error m/s
    DogAction('move_left', True)  # bool-error
    DogAction('turn_left', .3)
    DogAction(name='turn_right', speed=0)
    DogAction(name, speed=.8)
    DogAction('turn_left', dynamic)
    DogAction(TURN_LEFT, .3)
    DogAction(turn, .3)
    DogAction(either_turn, .3)
    DogAction('move_backward', speed=None)
    DogAction('move_forward', 1.1)  # range-error m/s
    DogAction('move_backward', speed=-.01)  # range-error
    DogAction('turn_left', .31)  # range-error rad/s
    DogAction(name='turn_right', speed=-.01)  # range-error
    DogAction(name, speed=1.01)  # range-error
    DogAction(TURN_LEFT, .31)  # range-error
    DogAction(turn, .31)  # range-error
    DogAction(either_turn, .31)  # range-error
    DogAction('move_forward', True)  # bool-error
    DogAction('turn_left', flag)  # bool-error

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

    robot.dog_action('move_forward', 1.0)
    robot.dog_action(name='move_backward', speed=0)
    robot.dog_action('move_left', .5)
    robot.dog_action('move_right', .5 + .01)  # range-error m/s
    robot.dog_action('turn_left', .3)
    robot.dog_action(name, speed=.9)
    robot.dog_action('turn_right', dynamic)
    robot.dog_action('move_forward', 1.01)  # range-error
    robot.dog_action(name='move_backward', speed=-.01)  # range-error
    robot.dog_action('turn_left', speed=pi / 4)  # range-error
    robot.dog_action(name='turn_right', speed=-.01)  # range-error
    robot.dog_action('turn_left', True)  # bool-error

    robot.move_forward(speed=0)
    robot.move_forward(duration=.5, speed=1)
    robot.move_backward(speed=dynamic)
    robot.move_backward(speed=1)
    robot.move_forward(speed=-.01)  # range-error
    robot.move_forward(speed=1.01)  # range-error
    robot.move_backward(speed=-.01)  # range-error
    robot.move_backward(speed=1.01)  # range-error
    robot.move_forward(speed=True)  # bool-error
    robot.move_backward(speed=flag)  # bool-error
    robot.move_left(speed=.5)
    robot.move_right(duration=1, speed=0)
    robot.move_left(speed=.51)  # range-error m/s
    robot.move_right(speed=-.1)  # range-error m/s
    robot.move_right(speed=flag)  # bool-error

    robot.turn_left(speed=0)
    robot.turn_left(speed=.3)
    robot.turn_right(speed=dynamic)
    robot.turn_right(speed=.3)
    robot.turn_left(speed=-.01)  # range-error
    robot.turn_left(speed=.31)  # range-error
    robot.turn_right(speed=-.01)  # range-error
    robot.turn_right(speed=.31)  # range-error
    robot.turn_left(speed=False)  # bool-error
    robot.turn_right(speed=True)  # bool-error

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

    robot.velocity(-1)
    robot.velocity(vx=1)
    robot.velocity(vx=dynamic)
    robot.velocity(-1.01)  # range-error
    robot.velocity(vx=1.01)  # range-error
    robot.velocity(vx=False)  # bool-error
    robot.velocity(vy=-.5, yaw=.3)
    robot.velocity(vy=dynamic, yaw=dynamic)
    robot.velocity(vy=.51)  # range-error m/s
    robot.velocity(yaw=pi / 4)  # range-error rad/s
    robot.velocity(vy=True)  # bool-error
    robot.velocity(yaw=flag)  # bool-error

"""Inputs checked by the optional mypy dog speed range plugin."""
from math import pi
from typing import Final, Literal

from lite3.sdk import (DevClient, DogAction, DogActionName, VelocityParameters,
                       validate_dog_action, validate_velocity)

TURN_LEFT: Final = 'turn_left'


def check(robot: DevClient, name: DogActionName, turn: Literal['turn_right'],
          either_turn: Literal['turn_left', 'turn_right'], dynamic: float,
          flag: bool) -> None:
    DogAction('forward')
    DogAction('forward', 0)
    DogAction('backward', speed=1.0)
    DogAction('turn_left', .3)
    DogAction(name='turn_right', speed=0)
    DogAction(name, speed=.8)
    DogAction('turn_left', dynamic)
    DogAction(TURN_LEFT, .3)
    DogAction(turn, .3)
    DogAction(either_turn, .3)
    DogAction('backward', speed=None)
    DogAction('forward', 1.1)  # range-error m/s
    DogAction('backward', speed=-.01)  # range-error
    DogAction('turn_left', .31)  # range-error rad/s
    DogAction(name='turn_right', speed=-.01)  # range-error
    DogAction(name, speed=1.01)  # range-error
    DogAction(TURN_LEFT, .31)  # range-error
    DogAction(turn, .31)  # range-error
    DogAction(either_turn, .31)  # range-error
    DogAction('forward', True)  # bool-error
    DogAction('turn_left', flag)  # bool-error

    validate_dog_action('forward', 1.0)
    validate_dog_action('backward', speed=0)
    validate_dog_action('turn_right', .3)
    validate_dog_action(name, speed=.9)
    validate_dog_action('turn_left', dynamic)
    validate_dog_action('forward', -1)  # range-error
    validate_dog_action(name='backward', speed=2)  # range-error
    validate_dog_action('turn_left', speed=.31)  # range-error
    validate_dog_action(name='turn_right', speed=-.01)  # range-error
    validate_dog_action('forward', False)  # bool-error

    robot.dog_action('forward', 1.0)
    robot.dog_action(name='backward', speed=0)
    robot.dog_action('turn_left', .3)
    robot.dog_action(name, speed=.9)
    robot.dog_action('turn_right', dynamic)
    robot.dog_action('forward', 1.01)  # range-error
    robot.dog_action(name='backward', speed=-.01)  # range-error
    robot.dog_action('turn_left', speed=pi / 4)  # range-error
    robot.dog_action(name='turn_right', speed=-.01)  # range-error
    robot.dog_action('turn_left', True)  # bool-error

    robot.forward(speed=0)
    robot.forward(.5, speed=1)
    robot.backward(speed=dynamic)
    robot.backward(speed=1)
    robot.forward(speed=-.01)  # range-error
    robot.forward(speed=1.01)  # range-error
    robot.backward(speed=-.01)  # range-error
    robot.backward(speed=1.01)  # range-error
    robot.forward(speed=True)  # bool-error
    robot.backward(speed=flag)  # bool-error

    robot.turn_left(0)
    robot.turn_left(speed=.3)
    robot.turn_right(speed=dynamic)
    robot.turn_right(.3)
    robot.turn_left(-.01)  # range-error
    robot.turn_left(speed=.31)  # range-error
    robot.turn_right(-.01)  # range-error
    robot.turn_right(speed=.31)  # range-error
    robot.turn_left(False)  # bool-error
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

    validate_velocity(-1)
    validate_velocity(vx=1)
    validate_velocity(vx=dynamic)
    validate_velocity(-1.01)  # range-error
    validate_velocity(vx=1.01)  # range-error
    validate_velocity(True)  # bool-error

    robot.velocity(-1)
    robot.velocity(vx=1)
    robot.velocity(vx=dynamic)
    robot.velocity(-1.01)  # range-error
    robot.velocity(vx=1.01)  # range-error
    robot.velocity(vx=False)  # bool-error

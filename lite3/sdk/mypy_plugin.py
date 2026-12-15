"""Optional mypy checks for literal values in ranged SDK parameters.

Install mypy and add ``lite3.sdk.mypy_plugin`` to its plugins setting.
Computed values remain subject to the SDK and server runtime checks.
"""
import math
from typing import Callable, List, Mapping, Optional, Type, Union, cast

from mypy.nodes import CallExpr, Expression, FloatExpr, IntExpr, OpExpr, RefExpr, StrExpr, UnaryExpr
from mypy.plugin import FunctionContext, MethodContext, Plugin
from mypy.types import Instance, LiteralType, UnionType, get_proper_type
from mypy.types import Type as MypyType

from lite3.protocol.dog import DOG_ACTIONS, SPEED_UNITS, DogActionName, DogActionSpec
from lite3.sdk.limits import (BASE_RANGE, DOG_SPEED_RANGE, DOG_SPEED_RANGES, HAND_RANGE, JOINT_RANGE,
                              SPEED_RANGE, VELOCITY_RANGES, ValueRange)


_TARGETS = {
    'base': BASE_RANGE, 'shoulder': JOINT_RANGE, 'elbow': JOINT_RANGE,
    'wrist': JOINT_RANGE, 'hand': HAND_RANGE,
}
_Context = Union[FunctionContext, MethodContext]
_Number = Union[int, float]


def _literal(expression: Expression) -> Optional[_Number]:
    if isinstance(expression, (IntExpr, FloatExpr)):
        return expression.value
    if isinstance(expression, RefExpr) and expression.fullname == 'math.pi':
        return math.pi
    if isinstance(expression, UnaryExpr) and expression.op in ('+', '-'):
        value = _literal(expression.expr)
        return None if value is None else (value if expression.op == '+' else -value)
    if isinstance(expression, OpExpr) and expression.op in ('+', '-', '*', '/'):
        left, right = _literal(expression.left), _literal(expression.right)
        if left is None or right is None:
            return None
        try:
            if expression.op == '+':
                return left + right
            if expression.op == '-':
                return left - right
            if expression.op == '*':
                return left * right
            if right != 0:
                return left / right
        except OverflowError:
            return None
    return None


def _degrees_literal(expression: Expression) -> Optional[_Number]:
    if not isinstance(expression, CallExpr) or not isinstance(expression.callee, RefExpr):
        return None
    name = expression.callee.fullname
    if name not in ('lite3.sdk.angles.Deg', 'lite3.sdk.angles.Rad'):
        return None
    if len(expression.args) != 1 or expression.arg_names[0] not in (None, 'value'):
        return None
    value = _literal(expression.args[0])
    if value is not None and name.endswith('.Rad'):
        try:
            return math.degrees(value)
        except OverflowError:
            return -math.inf if value < 0 else math.inf
    return value


def _check(context: _Context, ranges: Mapping[str, ValueRange], raw: bool = False,
           unit: str = 'degrees', reject_bool: bool = False) -> MypyType:
    for name, expressions, types in zip(context.callee_arg_names, context.args, context.arg_types):
        bounds = ranges.get(name) if name is not None else None
        if bounds is None:
            continue
        for expression, argument_type in zip(expressions, types):
            proper_type = get_proper_type(argument_type)
            choices = proper_type.items if isinstance(proper_type, UnionType) else [proper_type]
            if reject_bool and any(
                    (isinstance(choice, Instance) and choice.type.fullname == 'builtins.bool') or
                    (isinstance(choice, LiteralType) and choice.fallback.type.fullname == 'builtins.bool')
                    for choice in map(get_proper_type, choices)):
                context.api.fail('{} must be a numeric value; boolean values are invalid'.format(name),
                                 expression)
                continue
            value = _literal(expression) if raw else _degrees_literal(expression)
            if value is not None and not bounds.contains(value):
                suffix = ' in {}'.format(unit) if unit else ''
                context.api.fail('{} is outside the permitted range {}{}'.format(
                    name, bounds, suffix), expression)
    return context.default_return_type


def _targets(context: FunctionContext) -> MypyType:
    return _check(context, _TARGETS)


def _speed_function(context: FunctionContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE}, unit='degrees per second')


def _speed_method(context: MethodContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE}, unit='degrees per second')


def _numeric_speed(context: FunctionContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE}, raw=True, unit='degrees per second')


def _dog_speed(context: _Context, specs: List[DogActionSpec]) -> MypyType:
    # A dynamic name can select any of the remaining actions. Only reject a
    # literal if it exceeds the range of every possible action.
    bounds = DOG_SPEED_RANGE
    unit = ''
    if specs:
        fastest = max(specs, key=lambda spec: spec.max_speed)
        bounds = DOG_SPEED_RANGES[fastest.axis]
        if all(spec.speed_unit == fastest.speed_unit for spec in specs):
            unit = fastest.speed_unit
    return _check(context, {'speed': bounds}, raw=True, unit=unit, reject_bool=True)


def _dog_action(context: _Context) -> MypyType:
    specs: List[DogActionSpec] = []
    for name, expressions, types in zip(context.callee_arg_names, context.args, context.arg_types):
        if name != 'name' or not expressions:
            continue
        expression = expressions[0]
        if isinstance(expression, StrExpr):
            if expression.value in DOG_ACTIONS:
                specs.append(DOG_ACTIONS[cast(DogActionName, expression.value)])
        elif types:
            action_type = get_proper_type(types[0])
            choices = action_type.items if isinstance(action_type, UnionType) else [action_type]
            for choice in map(get_proper_type, choices):
                literal = choice.last_known_value if isinstance(choice, Instance) else choice
                if not isinstance(literal, LiteralType) or literal.value not in DOG_ACTIONS:
                    specs.clear()
                    break
                specs.append(DOG_ACTIONS[cast(DogActionName, literal.value)])
    return _dog_speed(context, specs)


def _dog_velocity(context: _Context) -> MypyType:
    for axis, bounds in VELOCITY_RANGES.items():
        _check(context, {axis: bounds}, raw=True, unit=SPEED_UNITS[axis], reject_bool=True)
    return context.default_return_type


class ArmRangePlugin(Plugin):
    def get_function_hook(self, fullname: str) -> Optional[Callable[[FunctionContext], MypyType]]:
        if fullname == 'lite3.sdk.records.arm.ArmTargets':
            return _targets
        if fullname in ('lite3.sdk._public_types.ArmAction', 'lite3.sdk._public_types.ArmJog'):
            return _speed_function
        if fullname == 'lite3.sdk.validation.validate_arm_jog':
            return _numeric_speed
        if fullname in ('lite3.sdk.managed._managed_types.DogAction',
                        'lite3.sdk.validation.validate_dog_action'):
            return _dog_action
        if fullname in ('lite3.sdk.records.dog.VelocityParameters',
                        'lite3.sdk.validation.validate_velocity'):
            return _dog_velocity
        return None

    def get_method_hook(self, fullname: str) -> Optional[Callable[[MethodContext], MypyType]]:
        owner, _, method = fullname.rpartition('.')
        if owner in ('lite3.sdk.devices.Arm', 'lite3.sdk.devices.ArmCommands'):
            if method == 'move_to':
                return lambda context: _check(context, _TARGETS) and _speed_method(context)
            if method == 'jog':
                return _speed_method
        if owner in ('lite3.sdk.devices.Dog', 'lite3.sdk.devices.DogCommands') and method in DOG_ACTIONS:
            spec = DOG_ACTIONS[cast(DogActionName, method)]
            return lambda context: _dog_speed(context, [spec])
        if fullname == 'lite3.sdk.devices.Dog.velocity':
            return _dog_velocity
        return None


def plugin(version: str) -> Type[Plugin]:
    return ArmRangePlugin

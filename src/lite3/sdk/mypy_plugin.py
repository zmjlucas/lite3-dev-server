"""Optional mypy checks for literal values in ranged arm SDK parameters.

Install mypy and add ``lite3.sdk.mypy_plugin`` to its plugins setting.
Computed values remain subject to the SDK and server runtime checks.
"""
import math
from typing import Callable, Mapping, Optional, Type, Union

from mypy.nodes import CallExpr, Expression, FloatExpr, IntExpr, OpExpr, RefExpr, UnaryExpr
from mypy.plugin import FunctionContext, MethodContext, Plugin
from mypy.types import Type as MypyType

from lite3.sdk.limits import BASE_RANGE, HAND_RANGE, JOINT_RANGE, SPEED_RANGE, ValueRange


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


def _check(context: _Context, ranges: Mapping[str, ValueRange], raw: bool = False) -> MypyType:
    for name, expressions in zip(context.callee_arg_names, context.args):
        bounds = ranges.get(name) if name is not None else None
        if bounds is None:
            continue
        for expression in expressions:
            value = _literal(expression) if raw else _degrees_literal(expression)
            if value is not None and not bounds.contains(value):
                units = 'degrees per second' if name == 'speed' else 'degrees'
                context.api.fail('{} is outside the permitted range {} in {}'.format(
                    name, bounds, units), expression)
    return context.default_return_type


def _targets(context: FunctionContext) -> MypyType:
    return _check(context, _TARGETS)


def _speed_function(context: FunctionContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE})


def _speed_method(context: MethodContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE})


def _numeric_speed(context: FunctionContext) -> MypyType:
    return _check(context, {'speed': SPEED_RANGE}, raw=True)


class ArmRangePlugin(Plugin):
    def get_function_hook(self, fullname: str) -> Optional[Callable[[FunctionContext], MypyType]]:
        if fullname == 'lite3.sdk.records.arm.ArmTargets':
            return _targets
        if fullname in ('lite3.sdk._public_types.ArmAction', 'lite3.sdk._public_types.ArmJog'):
            return _speed_function
        if fullname == 'lite3.sdk.validation.validate_arm_jog':
            return _numeric_speed
        return None

    def get_method_hook(self, fullname: str) -> Optional[Callable[[MethodContext], MypyType]]:
        if fullname in ('lite3.sdk.client.DevClient.arm_action',
                        'lite3.sdk.client.DevClient.arm_jog'):
            return _speed_method
        return None


def plugin(version: str) -> Type[Plugin]:
    return ArmRangePlugin

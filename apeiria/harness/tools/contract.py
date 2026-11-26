"""Resolve the fixed native tool contract from a handler's annotations."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import Parameter, iscoroutinefunction, signature
from types import UnionType
from typing import (
    Any,
    TypeAliasType,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)

from pydantic import BaseModel

from apeiria.harness.types import (
    Err,
    HarnessError,
    Ok,
    ToolError,
    ToolFailure,
    ToolOutput,
    ToolResult,
)

from .authoring import ToolContext


class ToolContractError(HarnessError):
    """Reject a declaration before it can expose an ambiguous execution contract."""


class ToolNotExecutedError(HarnessError):
    """Let trusted internal gates report a known pre-execution rejection."""

    def __init__(self, code: str, message: str) -> None:
        """Retain a stable code without exposing a raw exception body."""
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ToolContract:
    """Retain one validated input model and typed business output model."""

    name: str
    parameters: type[BaseModel]
    output: type[BaseModel]


def parse_tool_contract(name: str, handler: Callable[..., Any]) -> ToolContract:
    """Resolve exactly ``async handler(arguments, context) -> ToolResult[T]``.

    Args:
        name: Declared wire name used only in a safe diagnostic.
        handler: Native plugin function being registered.

    Returns:
        The concrete input and success-output models inferred from annotations.

    Raises:
        ToolContractError: If the signature, annotations or generic arguments do
            not match the supported contract.
    """
    metadata = cast("Any", handler)
    where = f"工具 {name}（{metadata.__module__}.{metadata.__qualname__}）"
    if not iscoroutinefunction(handler):
        reason = f"{where} 必须是 async 函数"
        raise ToolContractError(reason)
    try:
        parameters = tuple(signature(handler).parameters.values())
    except (TypeError, ValueError) as exc:
        reason = f"{where} 的函数签名无法解析"
        raise ToolContractError(reason) from exc
    if len(parameters) != 2:  # noqa: PLR2004 - fixed handler arity.
        reason = f"{where} 必须使用固定签名 (arguments, context)"
        raise ToolContractError(reason)
    if any(
        parameter.kind
        not in {Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD}
        or parameter.default is not Parameter.empty
        for parameter in parameters
    ):
        reason = f"{where} 的参数不能有默认值或可变形态"
        raise ToolContractError(reason)
    arguments_name, context_name = (parameter.name for parameter in parameters)
    try:
        hints = get_type_hints(handler, include_extras=True)
    except Exception as exc:  # annotation resolution can raise arbitrary name errors.
        reason = f"{where} 的类型注解无法解析"
        raise ToolContractError(reason) from exc
    missing = [
        field
        for field in (arguments_name, context_name, "return")
        if field not in hints
    ]
    if missing:
        reason = f"{where} 缺少类型注解: {', '.join(missing)}"
        raise ToolContractError(reason)
    arguments = hints[arguments_name]
    if not _is_concrete_model(arguments):
        reason = f"{where} 的 arguments 必须是具体 Pydantic 模型"
        raise ToolContractError(reason)
    if hints[context_name] is not ToolContext:
        reason = f"{where} 的 context 必须是 ToolContext"
        raise ToolContractError(reason)
    output = _result_output(hints["return"], where)
    return ToolContract(
        name=name,
        parameters=cast("type[BaseModel]", arguments),
        output=output,
    )


def adapt_handler(
    handler: Callable[..., Awaitable[ToolResult[Any]]],
    contract: ToolContract,
) -> Callable[..., Awaitable[ToolOutput]]:
    """Validate the business branch and translate it to the current execution ABI."""
    output = contract.output
    name = contract.name

    async def adapted(arguments: BaseModel, context: ToolContext) -> ToolOutput:
        """Reject mismatched runtime values instead of coercing them silently."""
        try:
            result = await handler(arguments, context)
        except ToolNotExecutedError as exc:
            return ToolOutput(
                phase="not_started",
                error=ToolError(code=exc.code, message=str(exc)),
            )
        if isinstance(result, Ok):
            if not isinstance(result.value, output):
                reason = f"工具 {name} 返回了不合约的成功值"
                raise ToolContractError(reason)
            return ToolOutput(
                business="ok",
                phase="completed",
                data=result.value.model_dump(mode="json"),
            )
        if isinstance(result, Err):
            failure = result.error
            if not isinstance(failure, ToolFailure):
                reason = f"工具 {name} 返回了无效失败"
                raise ToolContractError(reason)
            material = failure.material
            if material is not None and not isinstance(material, output):
                reason = f"工具 {name} 返回了不合约的失败材料"
                raise ToolContractError(reason)
            return ToolOutput(
                business="err",
                phase="completed",
                data=None if material is None else material.model_dump(mode="json"),
                error=ToolError(code=failure.code, message=failure.message),
            )
        reason = f"工具 {name} 返回了未知业务分支"
        raise ToolContractError(reason)

    adapted.__module__ = cast("Any", handler).__module__
    adapted.__name__ = name
    adapted.__qualname__ = cast("Any", handler).__qualname__
    adapted.__doc__ = handler.__doc__
    return adapted


def adapt_render(
    render: Callable[[Any], str], output: type[BaseModel]
) -> Callable[[ToolOutput], str]:
    """Validate the retained success value before a business renderer sees it."""

    def rendered(value: ToolOutput) -> str:
        if value.data is None:
            reason = "成功结果缺少可呈现的业务值"
            raise ToolContractError(reason)
        return render(output.model_validate(value.data))

    return rendered


def _is_concrete_model(value: object) -> bool:
    """Require a named Pydantic object model with no unresolved type parameters."""
    return (
        isinstance(value, type)
        and issubclass(value, BaseModel)
        and not value.__pydantic_root_model__
        and not getattr(value, "__type_params__", ())
        and not any(isinstance(argument, TypeVar) for argument in get_args(value))
    )


def _union_branches(hint: object) -> tuple[object, ...]:
    """Flatten a union while preserving the concrete branch annotations."""
    origin = get_origin(hint)
    if origin in {UnionType, Union}:
        return tuple(
            branch
            for argument in get_args(hint)
            for branch in _union_branches(argument)
        )
    return (hint,)


def _substitute(hint: object, values: dict[TypeVar, object]) -> object:
    """Replace type variables inside an already expanded alias value."""
    if isinstance(hint, TypeVar):
        return values.get(hint, hint)
    origin = get_origin(hint)
    if origin is None:
        return hint
    arguments = tuple(_substitute(argument, values) for argument in get_args(hint))
    if origin in {UnionType, Union}:
        return Union[arguments]  # noqa: UP007 - dynamic union argument tuple.
    return origin[arguments]


def _expand_alias(hint: object) -> object:
    """Expand PEP 695 type aliases until a concrete or builtin form remains."""
    origin = get_origin(hint)
    if not isinstance(origin, TypeAliasType):
        return hint
    parameters = tuple(
        parameter
        for parameter in origin.__type_params__
        if isinstance(parameter, TypeVar)
    )
    arguments = get_args(hint)
    if len(parameters) != len(arguments):
        return hint
    values = dict(zip(parameters, arguments, strict=True))
    return _expand_alias(_substitute(origin.__value__, values))


def _result_output(hint: object, where: str) -> type[BaseModel]:
    """Extract the identical success type from ``Ok[T] | Err[ToolFailure[T]]``."""
    expanded = _expand_alias(hint)
    if expanded is hint and isinstance(hint, TypeAliasType):
        reason = f"{where} 的返回类型必须先具体化"
        raise ToolContractError(reason)
    branches = _union_branches(expanded)
    successes: list[object] = []
    failures: list[object] = []
    for branch in branches:
        origin = get_origin(branch)
        arguments = get_args(branch)
        if origin is Ok and len(arguments) == 1:
            successes.append(arguments[0])
        elif origin is Err and len(arguments) == 1:
            failure = arguments[0]
            if get_origin(failure) is ToolFailure and len(get_args(failure)) == 1:
                failures.append(get_args(failure)[0])
            else:
                reason = f"{where} 的 Err 分支必须携带 ToolFailure[T]"
                raise ToolContractError(reason)
        else:
            reason = f"{where} 的返回类型必须是 ToolResult[T]"
            raise ToolContractError(reason)
    if len(successes) != 1 or len(failures) != 1:
        reason = f"{where} 的返回类型必须是 Ok[T] | Err[ToolFailure[T]]"
        raise ToolContractError(reason)
    success = successes[0]
    if success is not failures[0]:
        reason = f"{where} 的成功类型与失败材料类型不一致"
        raise ToolContractError(reason)
    if not _is_concrete_model(success):
        reason = f"{where} 的返回类型必须是具体 Pydantic 模型"
        raise ToolContractError(reason)
    return cast("type[BaseModel]", success)

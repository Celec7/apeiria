"""Capture stable tool schemas and exact runtime implementations per model step."""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from nonebot.log import logger
from pydantic import BaseModel, JsonValue, ValidationError

from apeiria.harness.types import (
    AgentRole,
    HarnessError,
    Invocation,
    ToolBatchError,
    ToolInfo,
    ToolOutput,
    ToolResult,
)
from apeiria.models import Tool, ToolCall

from .authoring import NoticeProvider, ToolContext

BackgroundHandler = Callable[[BaseModel, ToolContext], Awaitable[ToolOutput]]


@dataclass(frozen=True, slots=True)
class _Definition[P: BaseModel]:
    """Bind an immutable schema encoding to a specific Python registration."""

    owner: str
    name: str
    wire_name: str
    schema_json: str
    version: str
    registration_id: str
    parameters: type[P]
    handler: Callable[[P, ToolContext], Awaitable[ToolOutput]]
    effects: Literal["read", "action"]
    output: type[BaseModel] | None
    output_schema: dict[str, JsonValue] | None
    required_role: AgentRole | Callable[[Any], AgentRole]
    review: bool | Callable[[Any], bool]
    render: Callable[[ToolOutput], str] | None
    background: bool
    repeatable: bool
    control: Literal["finish"] | None = None
    exclusive: bool = False
    available: bool | Callable[[], Awaitable[bool]] = True
    notice: NoticeProvider[P] | None = None


@dataclass(frozen=True, slots=True)
class _Prepared:
    """Retain one validated call without rerunning parameter normalization later."""

    definition: _Definition[Any]
    invocation: Invocation
    arguments: BaseModel


@dataclass(frozen=True, slots=True)
class Batch:
    """Carry a fully validated response that cannot choose a new implementation."""

    _calls: tuple[_Prepared, ...]

    @property
    def invocations(self) -> tuple[Invocation, ...]:
        """Expose normalized declarations without granting handler access."""
        return tuple(item.invocation for item in self._calls)


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Own one model step's fixed schema set and corresponding implementations."""

    _definitions: tuple[_Definition[Any], ...]

    @property
    def schemas(self) -> tuple[Tool, ...]:
        """Return detached declarations without mutable access to cached schemas."""
        return tuple(
            Tool.model_validate_json(value.schema_json) for value in self._definitions
        )

    @property
    def definitions(self) -> tuple[ToolInfo, ...]:
        """Return immutable provenance for the exact declarations in this step."""
        return tuple(
            ToolInfo(
                owner=value.owner,
                name=value.name,
                wire_name=value.wire_name,
                version=value.version,
                registration_id=value.registration_id,
                effects=value.effects,
                background=value.background,
                repeatable=value.repeatable,
                control=value.control,
                exclusive=value.exclusive,
                output=value.output_schema,
            )
            for value in self._definitions
        )

    def prepare(self, calls: tuple[ToolCall, ...]) -> Batch:
        """Validate all call IDs, names, parameters and ending order before effects."""
        seen: set[str] = set()
        definitions = {value.wire_name: value for value in self._definitions}
        prepared = []
        for index, call in enumerate(calls):
            if call.id in seen:
                raise ToolBatchError(
                    "duplicate_call", "工具调用标识重复", call_id=call.id
                )
            seen.add(call.id)
            definition = definitions.get(call.name)
            if definition is None:
                raise ToolBatchError(
                    "unknown_tool", "工具不在本步骤声明中", call_id=call.id
                )
            if definition.control == "finish" and index != len(calls) - 1:
                raise ToolBatchError(
                    "invalid_end", "end_turn 必须位于工具批次末尾", call_id=call.id
                )
            try:
                arguments = definition.parameters.model_validate_json(
                    call.arguments, extra="forbid"
                )
            except ValidationError:
                raise ToolBatchError(
                    "invalid_arguments", "工具参数不符合声明", call_id=call.id
                ) from None
            required_role = (
                definition.required_role(arguments.model_copy(deep=True))
                if callable(definition.required_role)
                else definition.required_role
            )
            if required_role not in {"user", "superuser"}:
                reason = "工具 required_role 必须是 user 或 superuser"
                raise HarnessError(reason)
            invocation = Invocation(
                call_id=call.id,
                owner=definition.owner,
                name=definition.name,
                wire_name=definition.wire_name,
                version=definition.version,
                registration_id=definition.registration_id,
                arguments=json.dumps(
                    arguments.model_dump(mode="json", by_alias=True),
                    sort_keys=True,
                    ensure_ascii=False,
                    allow_nan=False,
                ),
                effects=definition.effects,
                background=definition.background,
                repeatable=definition.repeatable,
                control=definition.control,
                exclusive=definition.exclusive,
                output=definition.output_schema,
                required_role=required_role,
            )
            prepared.append(_Prepared(definition, invocation, arguments))
        if len(prepared) > 1 and any(item.definition.exclusive for item in prepared):
            raise ToolBatchError(
                "exclusive_tool", "该工具必须单独调用，不能与其他工具同批"
            )
        return Batch(tuple(prepared))


def _closed_objects(schema: Any) -> None:
    """Align nested model declarations with per-call rejection of extra fields."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" and "properties" in schema:
            schema["additionalProperties"] = False
        for value in schema.values():
            _closed_objects(value)
    elif isinstance(schema, list):
        for value in schema:
            _closed_objects(value)


class Tools:
    """Own registered definitions without starting a plugin or model lifecycle."""

    def __init__(self) -> None:
        """Prepare an instance-local definition directory without active resources."""
        self._definitions: dict[tuple[str, str], _Definition[Any]] = {}
        self._activated: dict[str, tuple[tuple[Any, ...], ...]] = {}

    def register_control[P: BaseModel](
        self,
        owner: str,
        name: str,
        *,
        description: str,
        parameters: type[P],
        handler: Callable[[P, ToolContext], Awaitable[ToolOutput]],
    ) -> str:
        """Register a Harness-owned control that ordinary tools cannot acquire."""
        return self._register(
            owner,
            name,
            description=description,
            parameters=parameters,
            handler=handler,
            effects="read",
            output=None,
            required_role="user",
            review=False,
            render=None,
            background=False,
            repeatable=False,
            control="finish",
            exclusive=False,
            available=True,
        )

    def register_result[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - trusted provider declaration.
        self,
        owner: str,
        name: str,
        *,
        description: str,
        handler: Callable[[P, Any], Awaitable[ToolResult[T]]],
        effects: Literal["read", "action"],
        required_role: AgentRole | Callable[[P], AgentRole] = "user",
        review: bool | Callable[[P], bool] = False,
        render: Callable[[T], str] | None = None,
        background: bool = False,
        repeatable: bool = False,
        exclusive: bool = False,
        available: bool | Callable[[], Awaitable[bool]] = True,
        notice: NoticeProvider[Any] | None = None,
    ) -> str:
        """Register a trusted built-in from the same typed author contract."""
        from .contract import adapt_handler, adapt_render, parse_tool_contract

        contract = parse_tool_contract(name, handler)
        return self._register(
            owner,
            name,
            description=description,
            parameters=contract.parameters,
            handler=adapt_handler(handler, contract),
            effects=effects,
            output=contract.output,
            required_role=required_role,
            review=review,
            render=(None if render is None else adapt_render(render, contract.output)),
            background=background,
            repeatable=repeatable,
            control=None,
            exclusive=exclusive,
            available=available,
            notice=notice,
        )

    def _register[P: BaseModel](  # noqa: PLR0913 - one internal declaration path.
        self,
        owner: str,
        name: str,
        *,
        description: str,
        parameters: type[P],
        handler: Callable[[P, ToolContext], Awaitable[ToolOutput]],
        effects: Literal["read", "action"],
        output: type[BaseModel] | None,
        required_role: AgentRole | Callable[[Any], AgentRole],
        review: bool | Callable[[Any], bool],
        render: Callable[[ToolOutput], str] | None,
        background: bool,
        repeatable: bool,
        control: Literal["finish"] | None,
        exclusive: bool,
        available: bool | Callable[[], Awaitable[bool]],
        notice: NoticeProvider[P] | None = None,
    ) -> str:
        """Register one declaration, rejecting conflicts rather than replacing.

        The native integration resolves owner from the current plugin. The explicit
        owner argument is intended for application assembly and trusted providers.
        """
        if (
            not owner
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", name)
            or effects not in {"read", "action"}
        ):
            reason = "工具需要有效归属、名称及 read/action 效果声明"
            raise HarnessError(reason)
        if output is not None and (
            not isinstance(output, type)
            or not issubclass(output, BaseModel)
            or output.__pydantic_root_model__
        ):
            reason = "工具输出必须是具体 Pydantic 模型"
            raise HarnessError(reason)
        if notice is not None and (effects != "action" or background):
            reason = "执行告知只适用于前台行动工具"
            raise HarnessError(reason)
        if background and effects == "action" and not review:
            reason = "后台行动工具必须声明 Review"
            raise HarnessError(reason)
        if (owner, name) in self._definitions:
            reason = "工具已经注册，请先移除旧注册再发布新实现"
            raise HarnessError(reason)
        wire = (
            name
            if owner in {"apeiria", "apeiria.background"}
            else f"{name}__{hashlib.sha256(owner.encode()).hexdigest()[:10]}"
        )
        if any(value.wire_name == wire for value in self._definitions.values()):
            reason = "工具声明名称冲突，不能覆盖已有工具"
            raise HarnessError(reason)
        if parameters.__pydantic_root_model__:
            reason = "工具参数需要具名字段模型，不能使用 RootModel"
            raise HarnessError(reason)
        schema = Tool(
            name=wire,
            description=description,
            parameters=parameters.model_json_schema(),
        )
        # Runtime validation forbids unknown fields even for default Pydantic models.
        _closed_objects(schema.parameters)
        encoded = json.dumps(
            schema.model_dump(mode="json"),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
        output_schema = None if output is None else output.model_json_schema()
        contract = json.dumps(
            {
                "background": background,
                "repeatable": repeatable,
                "effects": effects,
                "output": output_schema,
                "control": control,
                "exclusive": exclusive,
                **({"notice": True} if notice is not None else {}),
            },
            sort_keys=True,
        )
        version = hashlib.sha256(f"{encoded}:{contract}".encode()).hexdigest()
        registration = uuid4().hex
        self._definitions[(owner, name)] = _Definition(
            owner,
            name,
            wire,
            encoded,
            version,
            registration,
            parameters,
            handler,
            effects,
            output,
            output_schema,
            required_role,
            review,
            render,
            background,
            repeatable,
            control,
            exclusive,
            available,
            notice,
        )
        return registration

    def remove(self, owner: str, name: str) -> None:
        """Remove a definition without retaining execution rights in old snapshots."""
        self._definitions.pop((owner, name), None)

    def current(self, invocation: Invocation) -> bool:
        """Check registration identity rather than matching only schema or name."""
        value = self._definitions.get((invocation.owner, invocation.name))
        return value is not None and value.registration_id == invocation.registration_id

    def _activate(self, owners: Collection[str]) -> None:  # noqa: C901 - lifecycle gate.
        """Install or replace public declarations for each loaded owner."""
        from .declarations import declarations, fingerprint

        active = frozenset(owners)
        for owner in tuple(self._activated):
            if owner in active and declarations(owner):
                continue
            for current in tuple(self._definitions):
                if current[0] == owner:
                    self.remove(*current)
            self._activated.pop(owner, None)
        for owner in owners:
            declared = declarations(owner)
            if not declared:
                continue
            mark = fingerprint(owner)
            if self._activated.get(owner) == mark:
                continue
            for current in tuple(self._definitions):
                if current[0] == owner:
                    self.remove(*current)
            for value in declared:
                self.register_result(
                    value.owner,
                    value.name,
                    description=value.description,
                    handler=value.handler,
                    effects=value.effects,
                    required_role=value.required_role,
                    review=value.review,
                    render=value.render,
                    background=value.background,
                    repeatable=value.repeatable,
                    exclusive=value.exclusive,
                    available=value.available,
                    notice=value.notice,
                )
            self._activated[owner] = mark

    async def snapshot(self, owners: Collection[str]) -> Snapshot:
        """Activate selected owners and fix one model step's available tool set."""
        self._activate(owners)
        values = [
            definition
            for definition in self._selected(owners)
            if await self._available(definition)
        ]
        return Snapshot(tuple(values))

    async def check_available(self, definition: _Definition[Any]) -> bool:
        """Recheck one declaration's trusted premise immediately before execution."""
        return await self._available(definition)

    @staticmethod
    async def _available(definition: _Definition[Any]) -> bool:
        """Evaluate one availability declaration with fail-closed diagnostics."""
        if definition.available is True:
            return True
        if definition.available is False:
            return False
        try:
            result = await definition.available()
        except Exception as exc:  # noqa: BLE001 - unavailable must fail closed.
            logger.warning(
                "Tool {} availability check failed: {}",
                definition.wire_name,
                type(exc).__name__,
            )
            return False
        if result is True:
            return True
        if result is not False:
            logger.warning(
                "Tool {} availability check did not return bool",
                definition.wire_name,
            )
        return False

    def _selected(self, owners: Collection[str]) -> tuple[_Definition[Any], ...]:
        """Select owners in stable order without evaluating availability."""
        selected = frozenset(owners)
        return tuple(
            sorted(
                (
                    value
                    for value in self._definitions.values()
                    if value.owner in selected
                ),
                key=lambda value: value.wire_name,
            )
        )

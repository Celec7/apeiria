"""Describe immutable plugin policy and fully scoped event observations."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Kind = Literal["private", "group", "guild", "channel"]
type PluginName = Annotated[str, Field(min_length=1, max_length=256)]


class AccessError(ValueError):
    """Reject an invalid or stale plugin policy operation."""


class AccessConflictError(AccessError):
    """Preserve a policy changed after an administrator loaded its draft."""


class Context(BaseModel):
    """Keep known identities separate from unavailable native event fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    platform: str = Field(min_length=1, max_length=128)
    bot: str = Field(min_length=1, max_length=256)
    kind: Kind | None = None
    parent: str | None = Field(default=None, max_length=512)
    channel: str | None = Field(default=None, min_length=1, max_length=512)
    user: str | None = Field(default=None, min_length=1, max_length=512)


class Scope(BaseModel):
    """Match conjunctive conditions without interpreting absent observations as IDs."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    platform: str | None = Field(default=None, min_length=1, max_length=128)
    bot: str | None = Field(default=None, min_length=1, max_length=256)
    kind: Kind | None = None
    parent: str | None = Field(default=None, max_length=512)
    channel: str | None = Field(default=None, min_length=1, max_length=512)
    user: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def identity_namespace(self) -> Scope:
        """Require an explicit platform for scoped native identifiers."""
        if self.platform is None and any(
            value is not None
            for value in (self.bot, self.parent, self.channel, self.user)
        ):
            reason = "用户、Bot 和会话标识需要指定所属平台"
            raise ValueError(reason)
        return self

    def match(self, context: Context) -> bool | None:
        """Return unknown only when missing observations could change the result."""
        missing = False
        for name in type(self).model_fields:
            expected = getattr(self, name)
            if expected is None:
                continue
            observed = getattr(context, name)
            if observed is None:
                missing = True
            elif observed != expected:
                return False
        return None if missing else True


class Rule(BaseModel):
    """Give one allow or deny condition a stable administrator-visible identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    plugin: str | None = Field(default=None, min_length=1, max_length=256)
    action: Literal["allow", "deny"]
    scope: Scope = Field(default_factory=Scope)


class Policy(BaseModel):
    """Own paused plugins and unordered scope rules as one consistent policy."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    paused: tuple[PluginName, ...] = ()
    rules: tuple[Rule, ...] = ()

    @model_validator(mode="after")
    def unique(self) -> Policy:
        """Reject ambiguous identifiers instead of silently dropping policy entries."""
        if len(set(self.paused)) != len(self.paused):
            reason = "暂停插件名称不能重复"
            raise ValueError(reason)
        if len({rule.id for rule in self.rules}) != len(self.rules):
            reason = "访问规则 ID 不能重复"
            raise ValueError(reason)
        return self


class Decision(BaseModel):
    """Explain a policy result without claiming to grant native plugin permissions."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    allowed: bool
    reason: Literal["paused", "allow", "deny", "default", "unresolved"]
    revision: int
    rules: tuple[str, ...] = ()


class Snapshot(Policy):
    """Evaluate one committed policy without mutable caches or per-event writes."""

    revision: int = Field(ge=0)

    def applies(self, plugin: str | None) -> bool:
        """Avoid resolving native event identities when no policy applies."""
        return plugin in self.paused or any(
            rule.plugin is None or rule.plugin == plugin for rule in self.rules
        )

    def decide(self, plugin: str | None, context: Context) -> Decision:
        """Apply pause, known allow, known deny and conservative unknown handling."""
        if plugin is not None and plugin in self.paused:
            return Decision(allowed=False, reason="paused", revision=self.revision)
        matches: dict[str, list[str]] = {"allow": [], "deny": [], "unresolved": []}
        for rule in self.rules:
            if rule.plugin is not None and rule.plugin != plugin:
                continue
            match = rule.scope.match(context)
            if match is True:
                matches[rule.action].append(rule.id)
            elif match is None and rule.action == "deny":
                matches["unresolved"].append(rule.id)
        for reason in ("allow", "deny", "unresolved"):
            if matches[reason]:
                return Decision.model_validate(
                    {
                        "allowed": reason == "allow",
                        "reason": reason,
                        "revision": self.revision,
                        "rules": matches[reason],
                    }
                )
        return Decision(allowed=True, reason="default", revision=self.revision)

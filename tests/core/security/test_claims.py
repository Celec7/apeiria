"""Verify authentication, access, claims and secret boundaries."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from apeiria import config
from apeiria.platforms import (
    PlatformIdentity,
)
from apeiria.superusers.claims import CLAIM_SECONDS, Claims
from apeiria.superusers.service import Superusers

SUDO_SETUP = """
from nonebot import on_command

probe = on_command("sudo-probe", block=True)

@probe.handle()
async def probe_target():
    await probe.finish("probed")
"""


def test_superuser_claim_once_and_expiry(tmp_path) -> None:
    """Keep the token private and grant one identity exactly once."""
    config.initialize(tmp_path / "data/config.yaml")
    owner = Superusers()
    claims = Claims(tmp_path, owner)
    issued = claims.generate(now=100)
    assert issued.expires_at == 100 + CLAIM_SECONDS
    state = tmp_path / "data/superuser-claim.json"
    assert issued.token.encode() not in state.read_bytes()

    identity = PlatformIdentity("webchat", "alice")
    assert claims.claim(issued.token, identity, now=699)
    assert owner.allows(identity)
    assert not claims.claim(issued.token, identity, now=700)
    assert Claims(tmp_path).status(now=701).state == "claimed"
    assert config.load(tmp_path / "data/config.yaml").config.nonebot["superusers"] == [
        "webchat:alice"
    ]


def test_concurrent_superuser_claim_race(tmp_path) -> None:
    """Bind only one concurrent claimer to the private token."""
    config.initialize(tmp_path / "data/config.yaml")
    claims = Claims(tmp_path, Superusers())
    issued = claims.generate(now=100)
    identities = (
        PlatformIdentity("webchat", "alice"),
        PlatformIdentity("webchat", "bob"),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(
            pool.map(
                lambda identity: claims.claim(issued.token, identity, now=101),
                identities,
            )
        )
    assert sorted(results) == [False, True]
    stored = config.load(tmp_path / "data/config.yaml").config.nonebot["superusers"]
    assert len(stored) == 1


def test_bound_claim_recovers_same_identity_but_cannot_switch_owner(
    tmp_path, monkeypatch
) -> None:
    """Recover a YAML grant after a bound claim write fails without switching owners."""
    from typing import Literal

    from apeiria.superusers import claims as claims_module

    config.initialize(tmp_path / "data/config.yaml")
    claims = Claims(tmp_path, Superusers())
    issued = claims.generate(now=100)
    original = claims_module.management.change
    calls = 0

    def fail_once(
        path,
        identity: str,
        operation: Literal["grant", "revoke"],
        *,
        expected_revision: str,
    ):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError
        return original(path, identity, operation, expected_revision=expected_revision)

    monkeypatch.setattr(claims_module.management, "change", fail_once)
    with pytest.raises(claims_module.ClaimError):
        claims.claim(issued.token, PlatformIdentity("webchat", "alice"), now=101)
    assert claims.status(now=102).state == "bound"
    assert not claims.claim(issued.token, PlatformIdentity("webchat", "bob"), now=102)
    assert claims.claim(issued.token, PlatformIdentity("webchat", "alice"), now=103)
    assert config.load(tmp_path / "data/config.yaml").config.nonebot["superusers"] == [
        "webchat:alice"
    ]


def test_revoked_bound_claim_cannot_regrant(tmp_path, monkeypatch) -> None:
    """Prevent a retry from restoring an administrator-revoked grant."""
    from typing import Literal

    from apeiria.superusers import claims as claims_module

    config.initialize(tmp_path / "data/config.yaml")
    claims = Claims(tmp_path, Superusers())
    issued = claims.generate(now=100)

    def fail(
        _path,
        _identity: str,
        _operation: Literal["grant", "revoke"],
        *,
        expected_revision: str,
    ):
        del expected_revision
        raise OSError

    monkeypatch.setattr(claims_module.management, "change", fail)
    with pytest.raises(claims_module.ClaimError):
        claims.claim(issued.token, PlatformIdentity("webchat", "alice"), now=101)
    assert claims.status(now=102).state == "bound"
    assert claims.revoke().state == "revoked"
    assert not claims.claim(issued.token, PlatformIdentity("webchat", "alice"), now=103)
    assert (
        config.load(tmp_path / "data/config.yaml").config.nonebot.get("superusers", [])
        == []
    )

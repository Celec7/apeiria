"""Run one real-SDK native golden for each supported platform."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

PLATFORMS = (
    (
        "onebot.v11",
        "tests/compat/check_ingress.py::"
        "test_onebot_v11_keeps_card_nickname_and_native_role_separate",
    ),
    (
        "onebot.v12",
        "tests/compat/check_outgoing.py::"
        "test_onebot12_confirmed_native_send_uses_same_address_as_ingress",
    ),
    (
        "satori",
        "tests/compat/check_ingress.py::"
        "test_satori_preserves_member_identity_roles_and_confirmed_bot",
    ),
    (
        "discord",
        "tests/compat/check_ingress.py::"
        "test_discord_preserves_native_channel_and_guild_scope_without_metadata_calls",
    ),
    (
        "feishu",
        "tests/compat/check_feishu.py::"
        "test_feishu_native_send_checks_business_success_and_resolves_chat_mode",
    ),
    (
        "milky",
        "tests/compat/check_outgoing.py::"
        "test_milky_uses_native_sequence_scope_without_additional_platform_calls",
    ),
    (
        "qq",
        "tests/compat/check_outgoing.py::"
        "test_qq_native_confirmation_does_not_mistake_uploads_for_message_sends",
    ),
)


@pytest.mark.parametrize(("platform", "node"), PLATFORMS)
def test_platform_native_golden(platform: str, node: str) -> None:
    """Run one isolated real-SDK check for the named platform."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-q",
            node,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, (
        f"{platform} native golden failed:\n{result.stdout}\n{result.stderr}"
    )

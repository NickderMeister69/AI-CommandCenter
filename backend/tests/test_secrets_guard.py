from __future__ import annotations

import pytest

from aicc.domain.secrets_guard import (
    SecretDetectedError,
    ensure_no_secret,
    ensure_no_secret_in_mapping,
    find_secret,
    redact,
)

# Testwerte sind künstlich und keine echten Zugangsdaten.
SAMPLES = [
    "sk-ant-" + "a" * 30,
    "ghp_" + "b" * 30,
    "AKIA" + "C" * 16,
    "api_key = " + "x" * 12,
    "postgres://user:pa55word@db/x",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "Authorization: Bearer " + "abcDEF123" * 4,
]


@pytest.mark.parametrize("text", SAMPLES)
def test_detects_secret(text: str) -> None:
    assert find_secret(f"vorher {text} nachher") is not None


@pytest.mark.parametrize(
    "text", ["Bitte Tests ausführen", "Token-Verbrauch analysieren", "password policy prüfen"]
)
def test_normal_text_passes(text: str) -> None:
    assert find_secret(text) is None


def test_ensure_raises_with_field_name() -> None:
    with pytest.raises(SecretDetectedError, match="content"):
        ensure_no_secret("content", SAMPLES[0])


def test_forbidden_config_key() -> None:
    with pytest.raises(SecretDetectedError, match=r"config\.nested\.api_key"):
        ensure_no_secret_in_mapping("config", {"nested": {"api_key": "irrelevant"}})


def test_secret_in_config_list_value() -> None:
    with pytest.raises(SecretDetectedError):
        ensure_no_secret_in_mapping("config", {"args": ["--x", SAMPLES[1]]})


def test_harmless_config_passes() -> None:
    ensure_no_secret_in_mapping("config", {"binary": "claude", "args": ["-p"], "timeout": 600})


def test_redact() -> None:
    assert SAMPLES[0] not in redact(f"key {SAMPLES[0]}")

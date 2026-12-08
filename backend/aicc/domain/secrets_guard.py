"""Erkennung von Secrets in Eingaben und Logs.

Ziel: Secrets dürfen weder gespeichert noch protokolliert werden. Eingaben mit
erkannten Secrets werden abgelehnt (nicht stillschweigend bereinigt), damit der
Benutzer den Vorfall bemerkt und das Secret rotieren kann.

Die Erkennung ist heuristisch. Sie ersetzt keine Secret-Scanner in CI.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Private Key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("Anthropic/OpenAI-Key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}")),
    ("GitHub-Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}")),
    ("Slack-Token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("AWS-Access-Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Discord-Bot-Token", re.compile(r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,}")),
    ("Bearer-Token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{20,}=*")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    (
        "Zuweisung eines Secrets",
        re.compile(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|secret|password|passwd|client[_-]?secret)\b"
            r"\s*[:=]\s*['\"]?[^\s'\"]{8,}"
        ),
    ),
    ("Connection-String mit Passwort", re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:[^\s/@]+@")),
]

# Konfigurationsschlüssel, die nie in der Datenbank landen dürfen.
_FORBIDDEN_KEY = re.compile(r"(?i)(secret|token|password|passwd|api[_-]?key|credential|private[_-]?key)")


class SecretDetectedError(ValueError):
    """Eingabe enthält vermutlich ein Secret."""

    def __init__(self, field: str, kind: str) -> None:
        self.field = field
        self.kind = kind
        super().__init__(
            f"Feld „{field}“ enthält vermutlich ein Secret ({kind}). Die Eingabe wurde nicht gespeichert. "
            "Falls es sich um ein echtes Secret handelt: bitte sperren bzw. rotieren."
        )


def find_secret(text: str) -> str | None:
    for kind, pattern in _PATTERNS:
        if pattern.search(text):
            return kind
    return None


def ensure_no_secret(field: str, text: str | None) -> None:
    if text is None:
        return
    kind = find_secret(text)
    if kind:
        raise SecretDetectedError(field, kind)


def ensure_no_secret_in_mapping(field: str, data: Mapping[str, Any] | None) -> None:
    """Prüft Konfigurations-Dictionaries rekursiv auf verbotene Schlüssel und Werte."""
    if not data:
        return
    for key, value in data.items():
        path = f"{field}.{key}"
        if _FORBIDDEN_KEY.search(str(key)):
            raise SecretDetectedError(path, "verbotener Schlüsselname – Secrets gehören in den Secret-Store")
        if isinstance(value, Mapping):
            ensure_no_secret_in_mapping(path, value)
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                if isinstance(item, Mapping):
                    ensure_no_secret_in_mapping(f"{path}[{i}]", item)
                else:
                    ensure_no_secret(f"{path}[{i}]", str(item))
        elif value is not None:
            ensure_no_secret(path, str(value))


def redact(text: str) -> str:
    """Ersetzt erkannte Secrets – für Logausgaben."""
    for _, pattern in _PATTERNS:
        text = pattern.sub("[ENTFERNT]", text)
    return text

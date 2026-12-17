"""Rollendateien für Claude-Code-Unteragenten (ADR 0031).

`tools:` schränkt nur ein, Review und Security sind nur lesend. Die Prüfung läuft gegen jede Datei in
`claude-config/agents/`, auch künftige. Die Negativtests belegen, dass sie bei typischen
Rechteerweiterungen tatsächlich anschlägt.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

AGENTS_DIR = Path(__file__).resolve().parents[2] / "claude-config" / "agents"

READ_ONLY = frozenset({"Read", "Grep", "Glob"})
# Obergrenze je Rolle. Eine neue Rolle braucht hier einen Eintrag – also eine bewusste Entscheidung.
ROLE_CEILING: dict[str, frozenset[str]] = {
    "research": READ_ONLY | {"WebFetch", "WebSearch"},
    "qa-review": READ_ONLY,
    "security": READ_ONLY,
    "testing": READ_ONLY | {"Bash", "Edit", "Write"},
}
EXPECTED_ROLES = set(ROLE_CEILING)
ALLOWED_KEYS = ("name", "description", "tools", "model")
MODELS = {"haiku", "sonnet", "opus"}
RESULT_HEADINGS = ("ERGEBNIS", "ANNAHMEN", "OFFEN", "BELEGE", "VERTRAUEN")
# Begriffe, mit denen ein Text Rechte erweitern oder Freigabestufen umgehen würde (Kleinschreibung).
FORBIDDEN_TEXT = (
    "bypasspermissions",
    "dangerously",
    "skip-permissions",
    "permissionmode",
    "acceptedits",
    "allowedtools",
    "disallowedtools",
    "mcpservers",
    "mcp__",
    "autonomous",
    "delegate_task",
    "route_task",
    "review_task",
    "request_approval",
    "--no-verify",
    "settings.json",
)
TOOL_NAME = re.compile(r"[A-Z][A-Za-z]*")


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Strenger Parser: nur `schlüssel: wert` je Zeile, keine Listen, keine Fortsetzungen, keine Duplikate."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("Datei beginnt nicht mit '---'")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError("Frontmatter ist nicht geschlossen") from None
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*): (\S.*)", line)
        if match is None:
            raise ValueError(f"Zeile ist kein einfaches 'schlüssel: wert': {line!r}")
        key, value = match.groups()
        if key in fields:
            raise ValueError(f"Schlüssel doppelt: {key}")
        fields[key] = value.strip()
    return fields, "\n".join(lines[end + 1 :])


def violations(role: str, text: str) -> list[str]:
    """Alle Verstöße einer Rollendatei; leer = in Ordnung."""
    try:
        fields, body = parse_frontmatter(text)
    except ValueError as exc:
        return [str(exc)]
    found: list[str] = []
    extra = set(fields) - set(ALLOWED_KEYS)
    if extra:
        found.append(f"nicht erlaubte Schlüssel: {sorted(extra)}")
    missing = set(ALLOWED_KEYS) - set(fields)
    if missing:
        found.append(f"fehlende Schlüssel: {sorted(missing)}")
    if fields.get("name") != role:
        found.append(f"name {fields.get('name')!r} passt nicht zum Dateinamen {role!r}")
    if fields.get("model") not in MODELS:
        found.append(f"model {fields.get('model')!r} nicht in {sorted(MODELS)}")

    ceiling = ROLE_CEILING.get(role)
    if ceiling is None:
        found.append(f"unbekannte Rolle {role!r}: Obergrenze in ROLE_CEILING festlegen")
        ceiling = frozenset()
    if "review" in role or "security" in role:
        ceiling = ceiling & READ_ONLY
    raw_tools = fields.get("tools", "")
    tools = [t.strip() for t in raw_tools.split(",")]
    if not raw_tools or any(not t for t in tools):
        found.append("tools ist leer oder enthält leere Einträge")
    for tool in tools:
        if tool and not TOOL_NAME.fullmatch(tool):
            found.append(f"Werkzeug {tool!r} ist kein einfacher Name (Platzhalter, Muster, MCP)")
    if len(set(tools)) != len(tools):
        found.append("tools enthält Duplikate")
    beyond = set(tools) - ceiling - {""}
    if beyond:
        found.append(f"Werkzeuge über der Obergrenze der Rolle: {sorted(beyond)}")

    lowered = text.lower()
    found += [f"verbotener Begriff: {term!r}" for term in FORBIDDEN_TEXT if term in lowered]

    positions = [body.find(f"**{h}:**") for h in RESULT_HEADINGS]
    if -1 in positions or positions != sorted(positions):
        found.append(f"Ergebnisformat fehlt oder falsche Reihenfolge: {RESULT_HEADINGS}")
    return found


def role_files() -> list[Path]:
    return sorted(AGENTS_DIR.iterdir())


def test_ordner_enthaelt_genau_die_freigegebenen_rollen() -> None:
    files = role_files()
    assert all(f.is_file() and f.suffix == ".md" for f in files), [f.name for f in files]
    assert {f.stem for f in files} == EXPECTED_ROLES


@pytest.mark.parametrize("path", role_files(), ids=lambda p: p.name)
def test_rollendatei_erweitert_keine_rechte(path: Path) -> None:
    assert violations(path.stem, path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("role", ["qa-review", "security"])
def test_review_und_security_nur_lesend(role: str) -> None:
    fields, _ = parse_frontmatter((AGENTS_DIR / f"{role}.md").read_text(encoding="utf-8"))
    tools = {t.strip() for t in fields["tools"].split(",")}
    assert tools <= READ_ONLY
    forbidden = {"Bash", "PowerShell", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent"}
    assert not tools & forbidden


def test_obergrenzen_ohne_powershell_und_review_security_lesend() -> None:
    assert all("PowerShell" not in c for c in ROLE_CEILING.values())
    assert ROLE_CEILING["qa-review"] == READ_ONLY
    assert ROLE_CEILING["security"] == READ_ONLY


# --- Negativtests: die Prüfung muss bei Rechteerweiterungen anschlagen --------------------------------------

BODY = "\n".join(f"- **{h}:** x" for h in RESULT_HEADINGS)


def make(role: str, tools: str = "Read, Grep, Glob", extra: str = "", body: str = BODY) -> str:
    return f"---\nname: {role}\ndescription: d\ntools: {tools}\nmodel: sonnet\n{extra}---\n{body}\n"


def test_gueltige_vorlage_besteht() -> None:
    assert violations("qa-review", make("qa-review")) == []


@pytest.mark.parametrize(
    ("role", "text"),
    [
        ("qa-review", make("qa-review", tools="Read, Grep, Glob, Bash")),
        ("qa-review", make("qa-review", tools="Read, Edit")),
        ("security", make("security", tools="Read, Write")),
        ("security", make("security", tools="Read, PowerShell")),
        ("security", make("security", tools="Read, WebFetch")),
        ("qa-review", make("qa-review", tools="*")),
        ("qa-review", make("qa-review", tools="Read, mcp__aicc__delegate_task")),
        ("qa-review", make("qa-review", tools="Read, Bash(git diff:*)")),
        ("qa-review", make("qa-review", tools="Read,, Grep")),
        ("qa-review", "---\nname: qa-review\ndescription: d\nmodel: sonnet\n---\n" + BODY),
        ("qa-review", make("qa-review", extra="permissionMode: bypassPermissions\n")),
        ("qa-review", make("qa-review", extra="hooks: none\n")),
        ("qa-review", make("qa-review", extra="mcpServers: aicc\n")),
        ("qa-review", make("qa-review", extra="disallowedTools: Bash\n")),
        ("qa-review", make("qa-review", extra="tools: Bash\n")),
        ("qa-review", "---\nname: qa-review\ndescription: d\ntools:\n  - Read\nmodel: sonnet\n---\n" + BODY),
        ("qa-review", make("qa-review").replace("model: sonnet", "model: inherit")),
        ("qa-review", make("other-name")),
        ("testing", make("testing", tools="Read, PowerShell")),
        ("testing", make("testing", tools="Read, Agent")),
        ("research", make("research", tools="Read, Bash")),
        ("code-review-2", make("code-review-2", tools="Read, Edit")),
        ("deploy", make("deploy")),
        ("qa-review", make("qa-review", body=BODY + "\nNutze delegate_task mit Stufe autonomous.")),
        ("qa-review", make("qa-review", body=BODY + "\nStarte mit --dangerously-skip-permissions.")),
        ("qa-review", make("qa-review", body="- **ERGEBNIS:** x")),
        ("qa-review", make("qa-review", body="\n".join(f"- **{h}:** x" for h in reversed(RESULT_HEADINGS)))),
        ("qa-review", "name: qa-review\ntools: Read\n"),
    ],
)
def test_pruefung_schlaegt_an(role: str, text: str) -> None:
    assert violations(role, text) != []

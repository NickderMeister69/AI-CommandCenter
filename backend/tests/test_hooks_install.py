from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aicc import hooks_install as hi
from tests.conftest import migrate_db

URL = "http://127.0.0.1:8765/api/observe/claude-code"

FOREIGN = {
    "model": "opus",
    "permissions": {"allow": ["Bash(git status)"]},
    "hooks": {
        "PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "~/.claude/block-rm.sh"}]}
        ]
    },
}


def _settings(tmp_path: Path, data: object | None = None, raw: str | None = None) -> Path:
    path = tmp_path / "settings.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    elif data is not None:
        path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_install_into_empty_dir(tmp_path: Path) -> None:
    path, backup = hi.install(tmp_path, url=URL, account="privat", capture="full")
    assert backup is None
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data["hooks"]) == set(hi.EVENTS)
    handler = data["hooks"]["PreToolUse"][0]["hooks"][0]
    assert handler["type"] == "http"
    assert handler["url"] == URL
    assert handler["headers"]["X-AICC-Hook-Token"] == "$AICC_HOOK_TOKEN"  # kein Token in der Datei
    assert handler["allowedEnvVars"] == ["AICC_HOOK_TOKEN"]
    assert handler["headers"]["X-AICC-Account"] == "privat"
    assert "matcher" not in data["hooks"]["PreToolUse"][0]  # gilt für alle Werkzeuge


def test_foreign_settings_and_hooks_are_preserved(tmp_path: Path) -> None:
    _settings(tmp_path, FOREIGN)
    path, backup = hi.install(tmp_path, url=URL, account="petaFuel", capture="metadata")
    assert backup is not None and json.loads(backup.read_text()) == FOREIGN
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "opus"
    assert data["permissions"] == FOREIGN["permissions"]
    assert data["hooks"]["PreToolUse"][0] == FOREIGN["hooks"]["PreToolUse"][0]
    assert len(data["hooks"]["PreToolUse"]) == 2


def test_install_is_idempotent_and_updates_account(tmp_path: Path) -> None:
    _settings(tmp_path, FOREIGN)
    hi.install(tmp_path, url=URL, account="alt", capture="full")
    path, _ = hi.install(tmp_path, url=URL, account="neu", capture="metadata")
    data = json.loads(path.read_text(encoding="utf-8"))
    ours = [h for g in data["hooks"]["PreToolUse"] for h in g["hooks"] if hi._is_ours(h)]
    assert len(ours) == 1
    assert ours[0]["headers"]["X-AICC-Account"] == "neu"
    assert ours[0]["headers"]["X-AICC-Capture"] == "metadata"


def test_uninstall_restores_foreign_state(tmp_path: Path) -> None:
    _settings(tmp_path, FOREIGN)
    hi.install(tmp_path, url=URL, account="x", capture="full")
    path, removed, _ = hi.uninstall(tmp_path)
    assert removed == len(hi.EVENTS)
    assert json.loads(path.read_text(encoding="utf-8")) == FOREIGN


def test_uninstall_removes_empty_hooks_key(tmp_path: Path) -> None:
    _settings(tmp_path, {"model": "x"})
    hi.install(tmp_path, url=URL, account="", capture="full")
    path, _, _ = hi.uninstall(tmp_path)
    assert json.loads(path.read_text(encoding="utf-8")) == {"model": "x"}


def test_invalid_json_is_never_overwritten(tmp_path: Path) -> None:
    path = _settings(tmp_path, raw="{ kaputt")
    with pytest.raises(hi.HookInstallError, match="kein gültiges JSON"):
        hi.install(tmp_path, url=URL, account="", capture="full")
    assert path.read_text(encoding="utf-8") == "{ kaputt"


def test_bom_is_read_and_not_written(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"model": "x"}).encode())
    hi.install(tmp_path, url=URL, account="", capture="full")
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_status_reports_installation(tmp_path: Path) -> None:
    assert hi.status(tmp_path)["events"] == {}
    hi.install(tmp_path, url=URL, account="privat", capture="full")
    info = hi.status(tmp_path)
    assert set(info["events"]) == set(hi.EVENTS)
    assert info["missing"] == []
    assert info["events"]["Stop"]["account"] == "privat"


def test_two_config_dirs_for_two_accounts(tmp_path: Path) -> None:
    privat, firma = tmp_path / "privat", tmp_path / "firma"
    hi.install(privat, url=URL, account="privat", capture="full")
    hi.install(firma, url=URL, account="petaFuel", capture="metadata")
    assert hi.status(privat)["events"]["Stop"]["account"] == "privat"
    assert hi.status(firma)["events"]["Stop"]["capture"] == "metadata"


def test_cli_install_status_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], claude_cli: Any
) -> None:
    from aicc.__main__ import main
    from aicc.config import get_settings

    monkeypatch.setenv("AICC_HOOK_TOKEN_FILE", str(tmp_path / "token"))
    monkeypatch.setenv("AICC_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    migrate_db(f"sqlite:///{tmp_path / 'cli.db'}")  # die CLI migriert nicht selbst (ADR 0032)
    get_settings.cache_clear()
    try:
        cfg = str(tmp_path / "cfg")
        assert (
            main(["hooks", "install", "--config-dir", cfg, "--account", "privat", "--capture", "full"]) == 0
        )
        assert (tmp_path / "token").is_file()
        assert main(["hooks", "status", "--config-dir", cfg]) == 0
        out = capsys.readouterr().out
        assert "Konto: privat" in out
        assert "Konto „privat“ im Command Center hinterlegt" in out
        assert "Telemetrie (Tokens/Konto): eingerichtet" in out
        assert "MCP-Server „aicc“ in Claude Code eingetragen" in out
        assert any(c[0][:2] == ["mcp", "add"] and c[1] == Path(cfg) for c in claude_cli.calls)
        assert main(["hooks", "install", "--config-dir", cfg, "--account", "<böse>"]) == 1
        assert main(["hooks", "uninstall", "--config-dir", cfg]) == 0
        out = capsys.readouterr().out
        assert "13 Einträge" in out  # 12 Hooks + Telemetrie
        assert "MCP-Server „aicc“ aus Claude Code entfernt" in out

        from sqlalchemy import select

        from aicc.db import make_engine, make_session_factory
        from aicc.models import ClaudeProfile

        engine = make_engine(f"sqlite:///{tmp_path / 'cli.db'}")
        with make_session_factory(engine)() as db:
            profile = db.scalars(select(ClaudeProfile)).one()
            assert (profile.label, profile.capture) == ("privat", "full")
            assert profile.config_dir == cfg
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_telemetry_env_is_added_and_removed_without_touching_foreign_env(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"env": {"MY_VAR": "1"}}), encoding="utf-8")
    hi.install(tmp_path, url=URL, account="privat", capture="full", telemetry_port=8765)
    env = json.loads(path.read_text(encoding="utf-8"))["env"]
    assert env["MY_VAR"] == "1"
    assert env["OTEL_LOGS_EXPORTER"] == "otlp"
    assert env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"] == "http://127.0.0.1:8765/api/otel/v1/logs"
    assert env["OTEL_EXPORTER_OTLP_LOGS_HEADERS"] == "X-AICC-Client=claude-code-otel"
    assert not any(k.startswith("OTEL_LOG_") for k in env)  # keine Inhalte
    assert hi.status(tmp_path)["telemetry"] is True
    # erneute Einrichtung (z. B. anderer Port) ersetzt die eigenen Werte
    hi.install(tmp_path, url=URL, account="privat", capture="full", telemetry_port=9000)
    env = json.loads(path.read_text(encoding="utf-8"))["env"]
    assert env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"].startswith("http://127.0.0.1:9000/")
    hi.uninstall(tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["env"] == {"MY_VAR": "1"}


def test_foreign_otel_values_are_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    original = {"env": {"OTEL_LOGS_EXPORTER": "console"}}
    path.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(hi.HookInstallError, match="nicht überschrieben"):
        hi.install(tmp_path, url=URL, account="privat", capture="full", telemetry_port=8765)
    assert json.loads(path.read_text(encoding="utf-8")) == original


# Originale vor dem autouse-Fake aus conftest (Modulimport läuft vor den Fixtures)
_ORIGINAL_CLAUDE = hi._claude
_ORIGINAL_MCP_COMMAND = hi.mcp_command


def test_claude_cli_sets_config_dir_only_for_other_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append((args, kwargs["env"]))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(hi.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(hi.subprocess, "run", fake_run)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "geerbt"))
    monkeypatch.setattr(hi, "default_config_dir", lambda: tmp_path / ".claude")
    _ORIGINAL_CLAUDE(["mcp", "list"], tmp_path / ".claude")
    _ORIGINAL_CLAUDE(["mcp", "list"], tmp_path / ".claude-arbeit")
    assert seen[0][0] == ["/bin/claude", "mcp", "list"]
    assert "CLAUDE_CONFIG_DIR" not in seen[0][1]  # Standardkonto: keine geerbte Variable
    assert seen[1][1]["CLAUDE_CONFIG_DIR"] == str(tmp_path / ".claude-arbeit")
    cmd = _ORIGINAL_MCP_COMMAND(tmp_path / "backend")
    assert cmd == [
        "/bin/uv",
        "run",
        "--directory",
        str(tmp_path / "backend"),
        "--frozen",
        "python",
        "-m",
        "aicc",
        "mcp",
    ]


def test_missing_claude_or_uv_is_explained(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(hi.shutil, "which", lambda name: None)
    with pytest.raises(hi.HookInstallError, match="claude"):
        _ORIGINAL_CLAUDE(["mcp", "list"], None)
    with pytest.raises(hi.HookInstallError, match="uv"):
        _ORIGINAL_MCP_COMMAND(tmp_path)

"""Claude-Code-Konten: Profile, Anmeldestatus, Standardkonto, Starten, Einrichtung.

Betriebssystem und CLI werden durch `FakeHost` ersetzt – es wird nichts an der echten
Benutzerumgebung geändert und kein Programm gestartet.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.services.claude_accounts import AuthStatus, parse_auth_status


class FakeHost:
    can_switch = True

    def __init__(self) -> None:
        self.default_dir: str | None = None
        self.logins: dict[str | None, AuthStatus] = {}
        self.launched: list[tuple[str | None, str, dict[str, str]]] = []
        self.status_calls = 0
        self.available = True

    def claude_path(self) -> str | None:
        return "/usr/bin/claude" if self.available else None

    def auth_status(self, config_dir: str | None) -> AuthStatus:
        self.status_calls += 1
        return self.logins.get(config_dir, AuthStatus(state="logged_out"))

    def get_default_config_dir(self) -> str | None:
        return self.default_dir

    def set_default_config_dir(self, config_dir: str | None) -> None:
        self.default_dir = config_dir

    def launch(self, config_dir: str | None, cwd: str, extra_env: dict[str, str]) -> None:
        self.launched.append((config_dir, cwd, extra_env))


@pytest.fixture
def host(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeHost:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # Standardordner ~/.claude im Testordner
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    fake = FakeHost()
    client.app.state.claude_host = fake  # type: ignore[attr-defined]
    client.app.state.auth_cache.clear()  # type: ignore[attr-defined]
    return fake


def _create(client: TestClient, label: str, config_dir: str | None = None, capture: str = "metadata") -> Any:
    return client.post(
        "/api/claude/profiles", json={"label": label, "config_dir": config_dir, "capture": capture}
    )


def _by_label(data: dict[str, Any], label: str) -> dict[str, Any]:
    return next(p for p in data["profiles"] if p["label"] == label)


def test_profiles_show_login_and_default(client: TestClient, host: FakeHost, tmp_path: Path) -> None:
    work = str(tmp_path / "claude-work")
    host.logins[None] = AuthStatus(state="logged_in", auth_method="claude.ai", email="privat@example.invalid")
    host.logins[work] = AuthStatus(state="logged_in", auth_method="claude.ai", email="firma@example.invalid")
    assert _create(client, "privat", None, "full").status_code == 201
    r = _create(client, "petaFuel", work)
    assert r.status_code == 201, r.text
    data = r.json()
    privat, firma = _by_label(data, "privat"), _by_label(data, "petaFuel")
    assert privat["auth"]["email"] == "privat@example.invalid"
    assert firma["auth"]["email"] == "firma@example.invalid"
    assert privat["is_default"] is True  # keine Variable gesetzt → Standardordner ist aktiv
    assert data["default_profile_id"] == privat["id"]
    assert firma["effective_dir"] == work


def test_switch_default_account_with_one_call(client: TestClient, host: FakeHost, tmp_path: Path) -> None:
    work = str(tmp_path / "claude-work")
    _create(client, "privat")
    firma = _by_label(_create(client, "petaFuel", work).json(), "petaFuel")
    r = client.post(f"/api/claude/profiles/{firma['id']}/activate")
    assert r.status_code == 200, r.text
    assert host.default_dir == work
    assert r.json()["default_profile_id"] == firma["id"]
    privat = _by_label(r.json(), "privat")
    r = client.post(f"/api/claude/profiles/{privat['id']}/activate")
    assert host.default_dir is None  # zurück zum Standardordner = Variable entfernen
    assert r.json()["default_profile_id"] == privat["id"]
    types = [e["type"] for e in client.get("/api/events").json()]
    assert types.count("claude.account.activated") == 2


def test_duplicate_label_or_directory_rejected(client: TestClient, host: FakeHost, tmp_path: Path) -> None:
    work = str(tmp_path / "w")
    assert _create(client, "privat").status_code == 201
    assert _create(client, "PRIVAT", work).status_code == 409
    assert _create(client, "zwei", None).status_code == 409  # Standardordner schon vergeben
    assert _create(client, "relativ", "nur/relativ").status_code == 422
    assert _create(client, "böse<>", work).status_code == 422


def test_launch_only_in_allowed_directories(client: TestClient, host: FakeHost, tmp_path: Path) -> None:
    profile = _by_label(_create(client, "privat").json(), "privat")
    r = client.post(f"/api/claude/profiles/{profile['id']}/launch", json={})
    assert r.status_code == 200, r.text
    config_dir, cwd, env = host.launched[-1]
    assert config_dir is None and Path(cwd) == tmp_path / "home"
    assert env["AICC_HOOK_TOKEN"] == client.app.state.hook_token  # type: ignore[attr-defined]
    r = client.post(f"/api/claude/profiles/{profile['id']}/launch", json={"cwd": str(tmp_path)})
    assert r.status_code == 422
    proj = tmp_path / "proj"
    proj.mkdir()
    assert client.post("/api/projects", json={"name": "P", "path": str(proj)}).status_code == 201
    r = client.post(f"/api/claude/profiles/{profile['id']}/launch", json={"cwd": str(proj)})
    assert r.status_code == 200, r.text
    assert Path(host.launched[-1][1]) == proj


def test_auth_status_is_cached_and_refreshable(client: TestClient, host: FakeHost) -> None:
    _create(client, "privat")
    calls = host.status_calls
    client.get("/api/claude/accounts")
    client.get("/api/claude/accounts")
    assert host.status_calls == calls  # aus dem Zwischenspeicher
    client.get("/api/claude/accounts", params={"refresh": True})
    assert host.status_calls == calls + 1


def test_setup_writes_hooks_and_telemetry_into_profile_settings(
    client: TestClient, host: FakeHost, tmp_path: Path
) -> None:
    work = tmp_path / "claude-work"
    profile = _by_label(_create(client, "petaFuel", str(work)).json(), "petaFuel")
    assert profile["integration"] == {
        "hooks": False,
        "telemetry": False,
        "account_matches": False,
        "mcp": False,
        "problem": None,
    }
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup")
    assert r.status_code == 200, r.text
    settings = json.loads((work / "settings.json").read_text(encoding="utf-8"))
    env = settings["env"]
    assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/json"
    assert env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"].endswith("/api/otel/v1/logs")
    assert "OTEL_LOG_USER_PROMPTS" not in env  # Inhalte bleiben aus
    assert client.app.state.hook_token not in (work / "settings.json").read_text(encoding="utf-8")  # type: ignore[attr-defined]
    data = client.get("/api/claude/accounts").json()
    assert _by_label(data, "petaFuel")["integration"]["hooks"] is True
    assert _by_label(data, "petaFuel")["integration"]["telemetry"] is True
    assert _by_label(data, "petaFuel")["integration"]["account_matches"] is True
    assert _by_label(data, "petaFuel")["integration"]["mcp"] is True
    r = client.post(f"/api/claude/profiles/{profile['id']}/teardown")
    assert r.status_code == 200
    settings = json.loads((work / "settings.json").read_text(encoding="utf-8"))
    assert "env" not in settings and "hooks" not in settings


def test_setup_refuses_foreign_otel_configuration(client: TestClient, host: FakeHost, tmp_path: Path) -> None:
    work = tmp_path / "w"
    work.mkdir()
    original = {"env": {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318", "X": "1"}}
    (work / "settings.json").write_text(json.dumps(original), encoding="utf-8")
    profile = _by_label(_create(client, "firma", str(work)).json(), "firma")
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup")
    assert r.status_code == 422
    assert "nicht überschrieben" in r.json()["detail"]
    assert json.loads((work / "settings.json").read_text(encoding="utf-8")) == original
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup", params={"telemetry_on": False})
    assert r.status_code == 200, r.text


def test_activity_links_sessions_to_profile(client: TestClient, host: FakeHost) -> None:
    _create(client, "privat")
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    headers = {"X-AICC-Hook-Token": token, "X-AICC-Account": "privat", "X-AICC-Capture": "metadata"}
    client.post(
        "/api/observe/claude-code",
        json={"session_id": "s-1", "hook_event_name": "UserPromptSubmit", "prompt": "x"},
        headers=headers,
    )
    activity = _by_label(client.get("/api/claude/accounts").json(), "privat")["activity"]
    assert activity["active_sessions"] == 1


def test_delete_profile(client: TestClient, host: FakeHost) -> None:
    profile = _by_label(_create(client, "privat").json(), "privat")
    r = client.delete(f"/api/claude/profiles/{profile['id']}")
    assert r.status_code == 200
    assert r.json()["profiles"] == []
    assert client.delete(f"/api/claude/profiles/{profile['id']}").status_code == 404


def test_claude_missing_is_reported(client: TestClient, host: FakeHost) -> None:
    host.available = False
    assert client.get("/api/claude/accounts").json()["claude_available"] is False


@pytest.mark.parametrize(
    ("code", "out", "state", "email"),
    [
        (
            0,
            json.dumps({"authMethod": "claude.ai", "email": "a@example.invalid"}),
            "logged_in",
            "a@example.invalid",
        ),
        (
            0,
            json.dumps({"authMethod": "claude.ai", "account": {"emailAddress": "b@example.invalid"}}),
            "logged_in",
            "b@example.invalid",
        ),
        (1, json.dumps({"authMethod": "none"}), "logged_out", None),
        (0, "kein json", "logged_in", None),
        (2, "", "unknown", None),
    ],
)
def test_parse_auth_status(code: int, out: str, state: str, email: str | None) -> None:
    status = parse_auth_status(code, out)
    assert status.state == state
    assert status.email == email


def test_parse_auth_status_keeps_only_whitelisted_fields() -> None:
    secret = "sk-ant-" + "x" * 40
    status = parse_auth_status(0, json.dumps({"authMethod": "api_key", "apiKey": secret}))
    assert secret not in repr(status)


def test_setup_registers_mcp_server_in_the_profile_directory(
    client: TestClient, host: FakeHost, tmp_path: Path, claude_cli: Any
) -> None:
    work = tmp_path / "claude-work"
    profile = _by_label(_create(client, "zweit", str(work)).json(), "zweit")
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup")
    assert r.status_code == 200, r.text
    assert "MCP-Server „aicc“ in Claude Code eingetragen" in r.json()["message"]
    add = [c for c in claude_cli.calls if c[0][:2] == ["mcp", "add"]][-1]
    args, config_dir = add
    assert config_dir == work  # je Konto im eigenen Konfigurationsordner
    assert args[:6] == ["mcp", "add", "--scope", "user", "--transport", "stdio"]
    assert args[6:9] == ["aicc", "--", "uv"] and args[-2:] == ["aicc", "mcp"]
    # Teardown entfernt den Eintrag wieder
    r = client.post(f"/api/claude/profiles/{profile['id']}/teardown")
    assert r.status_code == 200 and "entfernt" in r.json()["message"]
    assert claude_cli.calls[-1][0] == ["mcp", "remove", "aicc", "--scope", "user"]
    assert _by_label(client.get("/api/claude/accounts").json(), "zweit")["integration"]["mcp"] is False


def test_failed_mcp_registration_keeps_hooks_and_names_reason(
    client: TestClient, host: FakeHost, tmp_path: Path, claude_cli: Any
) -> None:
    claude_cli.fail_add = True
    profile = _by_label(_create(client, "zweit", str(tmp_path / "cw")).json(), "zweit")
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup")
    assert r.status_code == 200, r.text
    assert "MCP-Server nicht eingetragen" in r.json()["message"]
    integration = _by_label(client.get("/api/claude/accounts").json(), "zweit")["integration"]
    assert integration["hooks"] is True and integration["mcp"] is False


def test_setup_without_mcp(client: TestClient, host: FakeHost, tmp_path: Path, claude_cli: Any) -> None:
    profile = _by_label(_create(client, "zweit", str(tmp_path / "cw")).json(), "zweit")
    r = client.post(f"/api/claude/profiles/{profile['id']}/setup", params={"mcp_on": False})
    assert r.status_code == 200
    assert not [c for c in claude_cli.calls if c[0][:2] == ["mcp", "add"]]

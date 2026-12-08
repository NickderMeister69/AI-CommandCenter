"""Kommandozeile: `python -m aicc serve | migrate | hooks …`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aicc.config import Settings, get_settings
from aicc.db import current_revision, make_engine, run_migrations
from aicc.logging_setup import configure_logging


def _register_profile(settings: Settings, label: str, config_dir: str | None, capture: str) -> None:
    """Legt das Konto im Command Center an bzw. aktualisiert es (für Kontowechsel und Anzeige)."""
    from aicc.db import make_session_factory
    from aicc.services import claude_accounts

    engine = make_engine(settings.database_url)
    run_migrations(engine)
    with make_session_factory(engine)() as db:
        claude_accounts.ensure_profile(db, label=label, config_dir=config_dir, capture=capture)
    engine.dispose()
    print(f"Konto „{label}“ im Command Center hinterlegt.")


def _hooks(args: argparse.Namespace, settings: Settings) -> int:
    from aicc import hooks_install
    from aicc.services.errors import ServiceError
    from aicc.services.observe import load_or_create_token, normalize_account

    config_dir = Path(args.config_dir).expanduser() if args.config_dir else hooks_install.default_config_dir()
    try:
        if args.action == "install":
            account = normalize_account(args.account)
            url = f"http://127.0.0.1:{settings.port}/api/observe/claude-code"
            path, backup = hooks_install.install(
                config_dir,
                url=url,
                account=account,
                capture=args.capture,
                telemetry_port=None if args.no_telemetry else settings.port,
            )
            print(f"Hooks eingetragen in: {path}")
            if backup:
                print(f"Sicherungskopie:      {backup}")
            print(f"Konto: {account or '(ohne Bezeichnung)'} · Erfassung: {args.capture}")
            print(
                "Tokens/Konto (OpenTelemetry): "
                + ("aus" if args.no_telemetry else "an – nur Verbrauchsdaten, keine Inhalte")
            )
            if account:
                _register_profile(settings, account, args.config_dir, args.capture)
            token = load_or_create_token(settings.hook_token_file)
            print(hooks_install.set_token_env(token))
            if not args.no_mcp:
                try:
                    print(hooks_install.register_mcp(config_dir))
                except hooks_install.HookInstallError as exc:
                    print(f"Hinweis: MCP-Server nicht eingetragen – {exc}", file=sys.stderr)
            print("Claude Code bitte neu starten, damit die Umgebungsvariable wirkt.")
        elif args.action == "uninstall":
            path, removed, backup = hooks_install.uninstall(config_dir)
            print(f"{removed} Einträge des Command Centers (Hooks, Telemetrie) entfernt aus {path}.")
            try:
                print(hooks_install.unregister_mcp(config_dir))
            except hooks_install.HookInstallError as exc:
                print(f"Hinweis: {exc}", file=sys.stderr)
            if backup:
                print(f"Sicherungskopie: {backup}")
        else:
            info = hooks_install.status(config_dir)
            print(f"Datei: {info['settings']}")
            if info["events"]:
                first = next(iter(info["events"].values()))
                print(
                    f"Installiert für {len(info['events'])} Ereignisse · Konto: {first['account'] or '–'} · "
                    f"Erfassung: {first['capture']} · Ziel: {first['url']}"
                )
            else:
                print("Keine Hooks des Command Centers eingetragen.")
            print(
                f"Telemetrie (Tokens/Konto): {'eingerichtet' if info['telemetry'] else 'nicht eingerichtet'}"
            )
            if info["missing"] and info["events"]:
                print(f"Fehlende Ereignisse: {', '.join(info['missing'])}")
            print(f"AICC_HOOK_TOKEN in dieser Shell gesetzt: {'ja' if info['token_env_set'] else 'nein'}")
    except hooks_install.HookInstallError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except ServiceError as exc:  # z. B. ungültige Kontobezeichnung
        print(f"Fehler: {exc.message}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aicc", description="AI Command Center – Backend")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="Backend starten")
    sub.add_parser("migrate", help="Datenbankschema auf den neuesten Stand bringen")
    sub.add_parser("mcp", help="MCP-Server für Claude Code (stdio) – wird von Claude Code gestartet")
    desk = sub.add_parser(
        "desktop", help="Backend starten und als App-Fenster öffnen (für die .exe/Autostart)"
    )
    desk.add_argument("--monitor", help="left (Standard), right, primary oder Nummer von links (0, 1, …)")
    desk.add_argument(
        "--no-window", action="store_true", help="nur das Backend starten, kein Fenster (Aufruf im Browser)"
    )
    hooks = sub.add_parser("hooks", help="Claude-Code-Anbindung (Hooks + Telemetrie) verwalten")
    hooks.add_argument("action", choices=["install", "uninstall", "status"])
    hooks.add_argument("--config-dir", help="Claude-Code-Konfigurationsordner (Standard: ~/.claude)")
    hooks.add_argument("--account", default="", help="Bezeichnung des Kontos, z. B. privat oder petaFuel")
    hooks.add_argument(
        "--no-telemetry",
        action="store_true",
        help="nur Hooks, keine OpenTelemetry-Verbrauchsdaten (Tokens, angemeldetes Konto)",
    )
    hooks.add_argument(
        "--no-mcp",
        action="store_true",
        help="MCP-Server „aicc“ nicht in Claude Code eintragen (Claude Code steuert dann keine Agenten)",
    )
    hooks.add_argument(
        "--capture",
        choices=["full", "metadata"],
        default="metadata",
        help="full = auch gekürzte Texte (Eingaben, Antworten, Befehle); metadata = nur Abläufe",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    if args.command == "desktop":
        from aicc.desktop import run as run_desktop

        if args.monitor:
            settings = settings.model_copy(update={"desktop_monitor": args.monitor})
        return run_desktop(settings, show_window=not args.no_window)

    if args.command == "mcp":
        from aicc.mcp_server import run_stdio

        run_stdio()
        return 0

    if args.command == "hooks":
        return _hooks(args, settings)

    if args.command == "migrate":
        engine = make_engine(settings.database_url)
        run_migrations(engine)
        print(f"Schema-Revision: {current_revision(engine)}")
        return 0

    import uvicorn

    from aicc.main import create_app

    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())

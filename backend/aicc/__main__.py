"""Kommandozeile: `python -m aicc serve | migrate | hooks …`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aicc.config import SERVER_LOOP, SHUTDOWN_TIMEOUT, Settings, get_settings
from aicc.db import SchemaError, ensure_schema_current, make_engine
from aicc.logging_setup import configure_logging


def _register_profile(settings: Settings, label: str, config_dir: str | None, capture: str) -> None:
    """Legt das Konto im Command Center an bzw. aktualisiert es (für Kontowechsel und Anzeige)."""
    from aicc.db import make_session_factory
    from aicc.services import claude_accounts

    engine = make_engine(settings.database_url)  # Schema wurde vorher geprüft (ADR 0032)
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
            if account:  # vor jeder Änderung: das Konto braucht ein aktuelles Schema
                ensure_schema_current(settings.database_url)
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
    except SchemaError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_SCHEMA
    return 0


EXIT_SCHEMA = 3  # Schema fehlt, ist veraltet oder unbekannt (ADR 0032)
EXIT_REFUSED = 4  # Migration abgelehnt oder Sperre belegt (auch `serve`), nichts verändert
EXIT_FAILED = 5  # Migration fehlgeschlagen, geprüfte Sicherung vorhanden


def _migrate(args: argparse.Namespace, settings: Settings) -> int:
    """Ohne --target nur Status (ändert nichts); mit --target kontrollierte Migration (ADR 0032)."""
    from aicc.db import MigrationFailed, MigrationRefused, migrate_to, schema_status

    if not args.target:
        try:
            status = schema_status(settings.database_url)
        except SchemaError as exc:
            print(f"Fehler: {exc}", file=sys.stderr)
            return EXIT_SCHEMA
        print(f"Datenbank:      {status.database}")
        print(f"Zustand:        {status.state}")
        print(f"Revision:       {status.current or '–'}")
        print(f"Head:           {status.head}")
        print(f"Ausstehend:     {', '.join(status.pending) or '–'}")
        if not status.ok:
            print(status.problem())
        return 0 if status.ok else EXIT_SCHEMA
    try:
        result = migrate_to(
            settings.database_url,
            args.target,
            fresh_only=args.fresh_only,
            host=settings.host,
            port=settings.port,
        )
    except (MigrationRefused, SchemaError) as exc:
        print(f"Abgelehnt, nichts verändert: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except MigrationFailed as exc:
        print(f"Migration fehlgeschlagen: {exc}", file=sys.stderr)
        if exc.backup:
            print(f"Geprüfte Sicherung: {exc.backup}", file=sys.stderr)
        return EXIT_FAILED
    if not result.changed:
        print(f"Schon auf {result.target}, nichts zu tun.")
        return 0
    print(f"Migriert: {result.previous or '(leer)'} → {result.target}")
    if result.backup:
        print(f"Geprüfte Sicherung: {result.backup}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aicc", description="AI Command Center – Backend")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="Backend starten")
    mig = sub.add_parser("migrate", help="Schema-Status anzeigen oder ausdrücklich migrieren (ADR 0032)")
    what = mig.add_mutually_exclusive_group()
    what.add_argument("--status", action="store_true", help="nur Status anzeigen (Standard)")
    what.add_argument("--target", metavar="REVISION", help="genau auf diese Revision migrieren (oder head)")
    mig.add_argument(
        "--fresh-only", action="store_true", help="nur eine leere Datenbank anlegen (Neuinstallation)"
    )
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
    if args.command == "migrate" and args.fresh_only and not args.target:
        parser.error("--fresh-only braucht --target")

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
        return _migrate(args, settings)

    import uvicorn

    from aicc.main import create_app

    try:
        app = create_app(settings)
    except SchemaError as exc:
        print(f"Start verweigert: {exc}", file=sys.stderr)
        return EXIT_SCHEMA
    try:
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_config=None,
            loop=SERVER_LOOP,
            timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
        )
    except SystemExit:  # uvicorn beendet jeden Startfehler mit 3 – hier nach Ursache trennen
        if app.state.startup_error:
            print(f"Start verweigert: {app.state.startup_error}", file=sys.stderr)
            return EXIT_REFUSED if app.state.startup_locked else EXIT_SCHEMA
        return 1  # z. B. Port belegt
    return 0


if __name__ == "__main__":
    sys.exit(main())

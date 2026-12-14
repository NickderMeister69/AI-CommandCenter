"""NUR FÜR TESTS: Nachbildung der dokumentierten Claude-Code-CLI-Ausgabe (keine echte KI).

Bildet ab, was die offizielle Dokumentation beschreibt (code.claude.com/docs/en/headless, cli-reference,
agent-sdk/typescript): ``--version``, ``auth status`` (JSON, Exitcode 0/1) und ``-p … --output-format
stream-json`` mit den Ereignissen system/init, assistant, user, result.

Steuerung über Umgebungsvariablen:
- FAKE_CLAUDE_LOG: Datei, in die Argumente, stdin und CLAUDE_CONFIG_DIR als JSON geschrieben werden
- FAKE_CLAUDE_MODE: success (Standard) | error | noresult | slow | logged_out | api_retry
  (api_retry: zwei CLI-interne API-Wiederholungen, danach Erfolg – alles in einem Prozess)
"""

from __future__ import annotations

import json
import os
import sys
import time


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main() -> int:
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_CLAUDE_MODE", "success")
    if args == ["--version"]:
        print("2.1.999 (Claude Code)")
        return 0
    if args[:2] == ["auth", "status"]:
        if mode == "logged_out":
            print(json.dumps({"loggedIn": False}))
            return 1
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "test@example.invalid"}))
        return 0

    stdin = sys.stdin.read()
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "args": args,
                    "stdin": stdin,
                    "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
                    "cwd": os.getcwd(),
                },
                fh,
            )
    sid = "00000000-test-sess"
    tools = args[args.index("--tools") + 1].split(",") if "--tools" in args else []
    emit(
        {
            "type": "system",
            "subtype": "init",
            "session_id": sid,
            "model": "claude-test-model",
            "claude_code_version": "2.1.999",
            "tools": [t for t in tools if t],
            "permissionMode": args[args.index("--permission-mode") + 1]
            if "--permission-mode" in args
            else "default",
            "cwd": os.getcwd(),
        }
    )
    if mode == "api_retry":
        for n in (1, 2):
            emit(
                {
                    "type": "system",
                    "subtype": "api_retry",
                    "session_id": sid,
                    "attempt": n,
                    "max_retries": 10,
                    "retry_delay_ms": 10,
                    "error_status": 529,
                    "error": "overloaded",
                }
            )
    print("Hinweis auf stderr, kein JSON", file=sys.stderr, flush=True)
    emit(
        {
            "type": "assistant",
            "session_id": sid,
            "parent_tool_use_id": None,
            "message": {
                "content": [
                    {"type": "text", "text": "Ich sehe mir die Logdatei an."},
                    {"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": "logs/app.log"}},
                ]
            },
        }
    )
    emit(
        {
            "type": "user",
            "session_id": sid,
            "parent_tool_use_id": None,
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "GEHEIM-INHALT"}]
            },
        }
    )
    emit(
        {
            "type": "assistant",
            "session_id": sid,
            "parent_tool_use_id": "tu2",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "tu3", "name": "Bash", "input": {"command": "rm -rf x"}}
                ]
            },
        }
    )
    emit(
        {
            "type": "user",
            "session_id": sid,
            "parent_tool_use_id": "tu2",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu3",
                        "is_error": True,
                        "content": "Permission denied",
                    }
                ]
            },
        }
    )
    if mode == "slow":
        time.sleep(30)
    if mode == "noresult":
        return 0
    usage = {
        "input_tokens": 12,
        "output_tokens": 340,
        "cache_read_input_tokens": 5000,
        "cache_creation_input_tokens": 800,
    }
    base = {
        "type": "result",
        "session_id": sid,
        "duration_ms": 4200,
        "duration_api_ms": 3900,
        "num_turns": 3,
        "total_cost_usd": 0.0421,
        "usage": usage,
        "modelUsage": {},
        "permission_denials": [
            {"tool_name": "Bash", "tool_use_id": "tu3", "tool_input": {"command": "rm -rf x"}}
        ],
    }
    if mode == "error":
        emit(
            {
                **base,
                "subtype": "error_max_turns",
                "is_error": True,
                "errors": ["Maximale Schrittzahl erreicht"],
            }
        )
        return 1
    emit(
        {
            **base,
            "subtype": "success",
            "is_error": False,
            "result": "Ursache: Timeout der Datenbankverbindung.",
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

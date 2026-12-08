from __future__ import annotations

import io
import json
import logging

from aicc.logging_setup import JsonFormatter, RedactingFilter


def _logger() -> tuple[logging.Logger, io.StringIO]:
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter())
    log = logging.getLogger("aicc.test.logging")
    log.handlers[:] = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    return log, buf


def test_numeric_format_args_survive_redaction() -> None:
    log, buf = _logger()
    log.info("Prozess %d gestartet auf %s", 4711, "127.0.0.1")
    assert json.loads(buf.getvalue())["msg"] == "Prozess 4711 gestartet auf 127.0.0.1"


def test_secret_in_args_and_extra_is_redacted() -> None:
    log, buf = _logger()
    secret = "ghp_" + "k" * 30
    log.info("Token %s", secret, extra={"detail": f"key={secret}"})
    out = buf.getvalue()
    assert secret not in out
    assert "[ENTFERNT]" in out

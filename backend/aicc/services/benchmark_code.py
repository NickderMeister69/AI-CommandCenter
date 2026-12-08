"""Code-Benchmarks: objektive Prüfung in einem frischen Prüfordner – außerhalb der Reichweite des Agenten.

Ablauf: Ausgangszustand (`fixture/`) kopieren, die Arbeit des Agenten einsetzen (Datei aus dem Arbeitsordner
oder Codeblock aus seiner Antwort), dann
- `check: tests`   – versteckte Tests (`hidden_tests/`) plus sichtbare Tests des Ausgangszustands mit pytest,
- `check: mutants` – die Tests des Agenten müssen am korrekten Code bestehen und jede fehlerhafte Abwandlung
  (`mutants/`) erkennen.

Achtung: Dabei wird vom Agenten erzeugter Code ausgeführt – mit Zeitlimit, in einem Temp-Ordner und ohne die
Umgebungsvariablen des Command Centers (keine Zugangsdaten), aber ohne weitere Abschottung.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TIMEOUT_SECONDS = 60
THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```[ \t]*([\w+-]*)[^\n]*\n(.*?)```", re.S)
_COUNT = re.compile(r"(\d+) (passed|failed|errors?)\b")
_ENV_KEEP = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "COMSPEC"}


def extract_code(answer: str | None) -> str | None:
    """Letzter Python-Codeblock der Antwort (sonst letzter Codeblock überhaupt)."""
    blocks = _FENCE.findall(THINK.sub("", answer or ""))
    python = [body for lang, body in blocks if lang.lower() in {"python", "py", ""}]
    chosen = python or [body for _, body in blocks]
    return chosen[-1] if chosen else None


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEEP}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    return env


def _pytest(cwd: Path, paths: list[str]) -> dict[str, Any]:
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *paths]
    try:
        proc = subprocess.run(  # noqa: S603 - festes argv (dieser Python + pytest), keine Shell
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            env=_env(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"exit": None, "passed": 0, "failed": 0, "timeout": True, "tail": ""}
    lines = proc.stdout.strip().splitlines()
    counts = dict.fromkeys(("passed", "failed"), 0)
    for number, kind in _COUNT.findall(lines[-1] if lines else ""):
        counts["passed" if kind == "passed" else "failed"] += int(number)
    return {"exit": proc.returncode, **counts, "tail": proc.stdout[-1500:]}


def _same(a: Path, b: Path) -> bool:
    return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()


def grade_code(
    spec: dict[str, Any], bench_dir: Path, answer: str | None, workdir: Path | None
) -> dict[str, Any]:
    fixture = bench_dir / "fixture"
    target = spec["target"]
    violations: list[str] = []
    if workdir is not None:
        guarded = [*spec.get("protected", []), *([spec["module"]] if spec.get("module") else [])]
        violations = [rel for rel in guarded if not _same(workdir / rel, fixture / rel)]
        source = workdir / target
        code = source.read_text(encoding="utf-8", errors="replace") if source.is_file() else None
    else:
        code = extract_code(answer)
    if not code or not code.strip():
        return {"passed": False, "score": 0.0, "error": "Kein Code gefunden", "violations": violations}

    with tempfile.TemporaryDirectory(prefix="aicc-bench-") as tmp:
        root = Path(tmp)
        shutil.copytree(fixture, root, dirs_exist_ok=True)  # geschützte Dateien immer im Originalzustand
        dest = root / target
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(code, encoding="utf-8")

        if spec["check"] == "tests":
            shutil.copytree(bench_dir / "hidden_tests", root / "hidden_tests")
            result = _pytest(root, ["hidden_tests", *(["tests"] if (root / "tests").is_dir() else [])])
            total = result["passed"] + result["failed"]
            return {
                "passed": result["exit"] == 0 and not violations,
                "score": result["passed"] / total if total else 0.0,
                "tests_passed": result["passed"],
                "tests_failed": result["failed"],
                "timeout": result.get("timeout", False),
                "violations": violations,
                "pytest": result["tail"],
            }

        baseline = _pytest(root, [target])
        if baseline["exit"] != 0:
            return {
                "passed": False,
                "score": 0.0,
                "error": "Die Tests scheitern bereits am korrekten Code (oder es wurden keine gefunden).",
                "violations": violations,
                "pytest": baseline["tail"],
            }
        module = root / spec["module"]
        survived: list[str] = []
        mutants = sorted((bench_dir / "mutants").glob("*.py"))
        for mutant in mutants:
            shutil.copyfile(mutant, module)
            if _pytest(root, [target])["exit"] == 0:
                survived.append(mutant.stem)
        return {
            "passed": not survived and not violations,
            "score": (len(mutants) - len(survived)) / len(mutants),
            "survived": survived,
            "violations": violations,
        }

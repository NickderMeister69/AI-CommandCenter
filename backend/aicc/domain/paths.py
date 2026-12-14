"""Vergleichsschlüssel für Projektpfade (ADR 0029).

Bewusst mit `ntpath` statt `os.path`: Der Schlüssel soll auf jeder Plattform gleich ausfallen
(Groß-/Kleinschreibung, Schrägstriche), sonst würden Tests unter POSIX Duplikate übersehen.
Kein `resolve()`: Symlinks und Laufwerkszuordnungen werden nicht aufgelöst – der Schlüssel
hängt nur am Text und ist damit stabil, auch wenn der Ordner (noch) nicht erreichbar ist.
Migration 0011 enthält eine eingefrorene Kopie; `tests/test_project_paths.py` hält beide gleich.
"""

from __future__ import annotations

import ntpath

_LONG = "\\\\?\\"
_LONG_UNC = "\\\\?\\UNC\\"


def path_key(path: str) -> str:
    r"""Normalisiert: `\\?\` entfernen, `/`→`\`, `..`/`.` auflösen, Kleinschreibung, ohne Endtrenner."""
    p = path.strip().replace("/", "\\")
    if p.upper().startswith(_LONG_UNC):
        p = "\\\\" + p[len(_LONG_UNC) :]
    elif p.startswith(_LONG):
        p = p[len(_LONG) :]
    return ntpath.normcase(ntpath.normpath(p))


def is_inside(key: str, root_key: str) -> bool:
    """Liegt `key` in `root_key` oder ist gleich? Beide schon normalisiert (`path_key`)."""
    if key == root_key:
        return True
    prefix = root_key if root_key.endswith("\\") else root_key + "\\"
    return key.startswith(prefix)

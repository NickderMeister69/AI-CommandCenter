Schreibe eine kurze Dokumentation (Markdown) für diese Python-Funktion. Sie soll erklären, was die Funktion tut,
welche Eingaben erlaubt sind, was sie zurückgibt, wann sie einen Fehler auslöst, und mindestens ein Beispiel als
Codeblock enthalten.

```python
import re

_UNITS = {"h": 3600, "m": 60, "s": 1}
_PART = re.compile(r"(\d+)([hms])")


def parse_duration(text: str) -> int:
    """Wandelt eine Angabe wie "1h30m" oder "45s" in Sekunden um."""
    text = text.strip().lower()
    if not text or _PART.sub("", text):
        raise ValueError(f"Ungültige Dauer: {text!r}")
    return sum(int(n) * _UNITS[u] for n, u in _PART.findall(text))
```

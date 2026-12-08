# parse_duration

`parse_duration(text)` wandelt eine Zeitangabe in Sekunden um und gibt sie als `int` zurück.

Erlaubt sind Zahlen mit den Einheiten `h` (Stunden), `m` (Minuten) und `s` (Sekunden), auch kombiniert
wie `1h30m`. Groß-/Kleinschreibung und Leerzeichen am Rand werden ignoriert.

Bei leerer oder ungültiger Eingabe löst die Funktion `ValueError` aus.

```python
parse_duration("1h30m")  # 5400
parse_duration("45s")    # 45
```

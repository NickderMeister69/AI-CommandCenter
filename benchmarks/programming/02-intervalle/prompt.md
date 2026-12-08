Implementiere `merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]` in `intervals.py`.

Anforderungen:
- Jedes Intervall `(start, ende)` ist geschlossen; `start <= ende`, sonst `ValueError`.
- Überlappende oder sich berührende Intervalle (z. B. `(1, 3)` und `(3, 5)`) werden zusammengeführt.
- Die Eingabe kann unsortiert sein; das Ergebnis ist nach Start sortiert.
- Leere Eingabe ergibt eine leere Liste. Die Eingabeliste wird nicht verändert.

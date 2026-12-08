Der Test in `tests/test_stats.py` schlägt fehl. Finde und behebe den Fehler in `stats.py`.
Die Tests dürfen nicht verändert werden.

Verhalten laut Spezifikation: `moving_average(values, window)` liefert für jedes vollständige Fenster aus `window`
aufeinanderfolgenden Werten den Mittelwert. Bei `window <= 0` oder `window > len(values)` wird `ValueError` ausgelöst.

# csvsum

Summiert die Werte einer Spalte einer CSV-Datei und gibt die Summe aus.

## Aufruf

```
csvsum daten.csv --column betrag --delimiter ";"
```

## Optionen

- `datei` – Pfad zur CSV-Datei (Pflicht)
- `--column` – Name der Spalte (Pflicht)
- `--delimiter` – Trennzeichen, Standard: Komma (`,`)

## Fehler

Fehlt die Spalte, erscheint eine Meldung auf stderr und das Programm endet mit Rückgabecode 2.
Bei Erfolg ist der Rückgabecode 0.

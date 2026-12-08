Der folgende Protokollauszug stammt von einem Dienst, der um 09:07 ausgefallen ist. Die Zeilen sind nummeriert.

```
01 2026-03-02 08:00:01 INFO  lager-dienst startet (Version 4.2.0)
02 2026-03-02 08:00:02 INFO  Verbindung zur Datenbank hergestellt
03 2026-03-02 08:00:05 INFO  Import-Warteschlange: 0 Einträge
04 2026-03-02 08:14:40 INFO  Import gestartet: lieferung-7781.csv
05 2026-03-02 08:14:41 INFO  1200 Zeilen gelesen
06 2026-03-02 08:15:10 WARN  Zeitüberschreitung bei Anfrage an preis-dienst (3 s), erneuter Versuch
07 2026-03-02 08:15:11 INFO  preis-dienst antwortet wieder
08 2026-03-02 08:20:00 INFO  Import abgeschlossen: 1200 Datensätze
09 2026-03-02 09:02:13 INFO  Import gestartet: lieferung-7782.csv
10 2026-03-02 09:02:14 INFO  98000 Zeilen gelesen
11 2026-03-02 09:05:31 INFO  Zwischenspeicher /var/data/tmp: 97 % belegt
12 2026-03-02 09:06:02 INFO  Schreibe Zwischenergebnis teil-12.bin
13 2026-03-02 09:06:03 INFO  Schreibe Zwischenergebnis teil-13.bin
14 2026-03-02 09:06:04 ERROR OSError: [Errno 28] No space left on device: '/var/data/tmp/teil-14.bin'
15 2026-03-02 09:06:04 ERROR Import abgebrochen: lieferung-7782.csv
16 2026-03-02 09:06:05 WARN  Wiederhole Import in 60 s
17 2026-03-02 09:07:05 ERROR OSError: [Errno 28] No space left on device: '/var/data/tmp/teil-01.bin'
18 2026-03-02 09:07:05 ERROR Gesundheitsprüfung fehlgeschlagen: Schreibtest
19 2026-03-02 09:07:06 FATAL Dienst wird beendet (Exitcode 1)
```

Bestimme die eigentliche Ursache des Ausfalls (nicht nur ein Symptom) und nenne die Nummer der Zeile, in der sie
zum ersten Mal sichtbar wird. Antworte kurz in diesem Format:

Ursache: …
Zeile: …
Begründung: (höchstens zwei Sätze)

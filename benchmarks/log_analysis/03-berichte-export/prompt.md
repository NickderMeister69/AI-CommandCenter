Ein nächtlicher Export ist fehlgeschlagen. Nummerierter Protokollauszug:

```
01 2026-09-20 22:00:00 INFO  Nachtlauf berichte-export gestartet
02 2026-09-20 22:00:01 INFO  Lese Auftragsliste (14 Berichte)
03 2026-09-20 22:00:02 WARN  DNS-Auflösung von ablage.example.internal langsam (1,8 s)
04 2026-09-20 22:00:04 INFO  DNS-Auflösung erfolgreich
05 2026-09-20 22:00:05 INFO  Erzeuge Bericht 1/14
06 2026-09-20 22:01:40 INFO  Erzeuge Bericht 14/14
07 2026-09-20 22:01:41 INFO  Verbinde mit ablage.example.internal:443
08 2026-09-20 22:01:41 DEBUG TLS-Handshake beginnt
09 2026-09-20 22:01:41 DEBUG Serverzertifikat: CN=ablage.example.internal, gültig bis 2026-09-19
10 2026-09-20 22:01:41 DEBUG Systemzeit: 2026-09-20T22:01:41Z
11 2026-09-20 22:01:41 ERROR TLS-Fehler: certificate verify failed: certificate has expired
12 2026-09-20 22:01:42 WARN  Upload fehlgeschlagen, neuer Versuch in 30 s
13 2026-09-20 22:02:12 ERROR TLS-Fehler: certificate verify failed: certificate has expired
14 2026-09-20 22:02:12 ERROR Nachtlauf berichte-export fehlgeschlagen: 0/14 Berichte abgelegt
```

Nenne die Ursache und die Nummer der Zeile, in der der Fehler zuerst gemeldet wird. Format:

Ursache: …
Zeile: …

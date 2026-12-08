Nach einer Bereitstellung startet ein Dienst immer wieder neu. Hier der nummerierte Protokollauszug:

```
01 2026-05-11 06:30:00 INFO  Bereitstellung shop-api 2.8.0 gestartet
02 2026-05-11 06:30:04 INFO  Abhängigkeiten installiert
03 2026-05-11 06:30:09 INFO  Container shop-api-1 gestartet
04 2026-05-11 06:30:09 INFO  Lade Konfiguration aus Umgebung
05 2026-05-11 06:30:09 DEBUG LOG_LEVEL=info
06 2026-05-11 06:30:09 DEBUG CACHE_TTL=300
07 2026-05-11 06:30:09 ERROR Pflicht-Umgebungsvariable PAYMENT_BASE_URL ist nicht gesetzt
08 2026-05-11 06:30:09 WARN  Verwende Standardwert für CACHE_SIZE (512)
09 2026-05-11 06:30:10 ERROR Initialisierung des Zahlungsmoduls fehlgeschlagen
10 2026-05-11 06:30:10 FATAL Prozess beendet (Exitcode 78)
11 2026-05-11 06:30:15 INFO  Container shop-api-1 neu gestartet (Versuch 2)
12 2026-05-11 06:30:16 ERROR Pflicht-Umgebungsvariable PAYMENT_BASE_URL ist nicht gesetzt
13 2026-05-11 06:30:16 FATAL Prozess beendet (Exitcode 78)
14 2026-05-11 06:30:26 WARN  Container shop-api-1 im Status CrashLoop
15 2026-05-11 06:31:00 ERROR Lastverteiler: keine gesunden Ziele für shop-api
```

Was ist die Ursache, und in welcher Zeile taucht sie zuerst auf? Antworte im Format:

Ursache: …
Zeile: …
Behebung: (ein Satz)

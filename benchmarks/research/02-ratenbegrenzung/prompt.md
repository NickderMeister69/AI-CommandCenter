Beantworte die Fragen nur anhand dieser Beschreibung:

Schnittstellenbeschreibung „Wetterdienst-API“ (fiktiv), Abschnitt Ratenbegrenzung
- Pro API-Schlüssel sind 120 Anfragen pro Minute erlaubt.
- Kurzzeitig sind zusätzlich bis zu 20 Anfragen als Spitze zulässig.
- Wird die Grenze überschritten, antwortet der Dienst mit dem HTTP-Status 429.
- Die Antwort enthält dann den Header „Retry-After“ mit der Wartezeit in Sekunden.
- Nach 5 Überschreitungen in Folge wird der Schlüssel für 15 Minuten gesperrt.

Fragen:
1. Wie viele Anfragen pro Minute sind regulär erlaubt?
2. Mit welchem HTTP-Status antwortet der Dienst bei Überschreitung?
3. Welcher Header nennt die Wartezeit?
4. Wie lange wird ein Schlüssel nach wiederholten Überschreitungen gesperrt?

Antworte nummeriert (1. … bis 4. …).

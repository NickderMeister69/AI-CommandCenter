# ADR 0020 – Korrekturquote als Kriterium der Freigabestufe

Status: angenommen (2026-12-08) · Bezug: ADR 0017 (Nachtrag Korrekturquote), ADR 0018

## Kontext

ADR 0017 misst die Korrekturquote je Agent und Kategorie: Das ist der Anteil abgeschlossener echter Aufgaben, bei denen mindestens ein
Review abgelehnt wurde. Bisher wurde sie nur angezeigt; eine Schwelle für die Stufen sollte eine eigene ADR festlegen.
Die Policy (ADR 0018) blockiert Delegation bereits ab 30 % (mindestens 5 Aufgaben). Dadurch zeigte die Stufe
„assistierend“ oder „mit Review“ an, obwohl der Agent wegen Nacharbeit gar keine Aufträge mehr bekam.

## Entscheidung

- Liegt die Korrekturquote über 30 % und gibt es mindestens 5 abgeschlossene echte Aufgaben, wird die Stufe um eine Stufe
  herabgesetzt. Das ist dieselbe Abstufung wie bei gescheiterten echten Aufgaben (ADR 0017), Quelle `performance`.
  Treffen beide Gründe zu, sinkt die Stufe trotzdem nur um eine Stufe; die Begründung nennt dann beide.
- Die Schwellen stehen einmal in `services/benchmark.py`
  (`MAX_CORRECTION_RATE`, `MIN_CORRECTION_SAMPLE`); die Policy verwendet dieselben Werte.
- Die Stufe wird nach jedem Benchmark-Lauf neu berechnet und jetzt auch dann, wenn ein Review über `review_task` eine Aufgabe
  abschließt.
- Die Stufe wird jedes Mal aus den Messdaten neu abgeleitet. Sinkt die Quote durch saubere Ergebnisse wieder,
  steigt die Stufe automatisch zurück. Eine Festlegung durch den Benutzer bleibt bestehen, kann aber wie bisher herabgesetzt werden.

## Alternativen

- Nur in der Policy blockieren (bisher): Stufe und tatsächliche Verwendung widersprachen sich.
- Sperre statt Abstufung: zu hart für eine Quote, die bei wenigen Aufgaben stark schwankt.

## Konsequenzen

- Stufe und Empfehlung stimmen überein; die Seite „Benchmark“ zeigt den Grund der Abstufung.
- Schließen Benutzer eine Aufgabe ohne `review_task` ab (z. B. über die Oberfläche), wird die Stufe erst beim
  nächsten Benchmark-Lauf neu berechnet.
- Schwellen sind Startwerte; Änderung nur mit neuer ADR.

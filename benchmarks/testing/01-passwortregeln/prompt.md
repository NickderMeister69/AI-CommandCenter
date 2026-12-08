Schreibe pytest-Tests für `password.py` in die Datei `tests/test_password.py`.
Die Tests sollen das spezifizierte Verhalten vollständig prüfen, sodass fehlerhafte Abwandlungen der Funktion auffallen.
`password.py` darf nicht verändert werden.

Spezifikation von `is_strong(pw: str) -> bool` – wahr genau dann, wenn:
- mindestens 12 Zeichen,
- mindestens ein Großbuchstabe, ein Kleinbuchstabe und eine Ziffer,
- mindestens ein Zeichen, das weder Buchstabe noch Ziffer ist,
- keine Leerzeichen.

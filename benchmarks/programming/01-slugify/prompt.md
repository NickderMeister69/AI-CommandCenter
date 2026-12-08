Implementiere die Funktion `slugify(text: str) -> str` in `slugify.py`.

Anforderungen:
- Ergebnis nur aus Kleinbuchstaben a–z, Ziffern 0–9 und einfachen Bindestrichen.
- Umlaute werden umgeschrieben: ä → ae, ö → oe, ü → ue, ß → ss (auch Großbuchstaben: Ä → ae usw.).
- Jede Folge anderer Zeichen (Leerzeichen, Satzzeichen, …) wird zu genau einem Bindestrich.
- Keine Bindestriche am Anfang oder Ende.
- Ist das Ergebnis leer, wird `ValueError` ausgelöst.
- Nur die Standardbibliothek verwenden.

Schreibe eine README (Markdown) für dieses Kommandozeilenwerkzeug. Sie soll Zweck, Aufruf, alle Optionen mit
Standardwerten, das Verhalten bei Fehlern (inklusive Rückgabecode) und ein Aufrufbeispiel als Codeblock enthalten.

```python
import argparse, csv, sys

def main() -> int:
    p = argparse.ArgumentParser(prog="csvsum", description="Summiert eine Spalte einer CSV-Datei.")
    p.add_argument("datei")
    p.add_argument("--column", required=True, help="Name der Spalte")
    p.add_argument("--delimiter", default=",", help="Trennzeichen (Standard: Komma)")
    args = p.parse_args()
    with open(args.datei, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh, delimiter=args.delimiter)
        if args.column not in (reader.fieldnames or []):
            print(f"Spalte {args.column} fehlt", file=sys.stderr)
            return 2
        print(sum(float(row[args.column]) for row in reader))
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

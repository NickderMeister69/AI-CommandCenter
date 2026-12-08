Kunden melden falsche Summen im Warenkorb. Der Test in `tests/test_cart.py` schlägt fehl.
Behebe die Fehler in `cart.py`, ohne die Tests zu verändern.

Spezifikation von `total(items, discount_percent=0)`:
- `items` ist eine Liste von `(preis_in_cent: int, menge: int)`.
- Summe = Σ preis × menge; danach wird der Rabatt in Prozent abgezogen und kaufmännisch auf ganze Cent gerundet
  (0,5 wird aufgerundet).
- Rabatt außerhalb 0–100 oder negative Menge → `ValueError`.

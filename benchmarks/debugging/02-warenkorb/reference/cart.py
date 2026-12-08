from decimal import ROUND_HALF_UP, Decimal


def total(items: list[tuple[int, int]], discount_percent: float = 0) -> int:
    """Summe in Cent nach Rabatt."""
    if not 0 <= discount_percent <= 100:
        raise ValueError("Rabatt muss zwischen 0 und 100 liegen")
    if any(qty < 0 for _, qty in items):
        raise ValueError("negative Menge")
    subtotal = sum(price * qty for price, qty in items)
    value = Decimal(subtotal) * (Decimal(100) - Decimal(str(discount_percent))) / Decimal(100)
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))

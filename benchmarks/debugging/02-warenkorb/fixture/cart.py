def total(items: list[tuple[int, int]], discount_percent: float = 0) -> int:
    """Summe in Cent nach Rabatt."""
    if not 0 <= discount_percent <= 100:
        raise ValueError("Rabatt muss zwischen 0 und 100 liegen")
    subtotal = sum(price for price, qty in items)
    return int(subtotal * (1 - discount_percent / 100))

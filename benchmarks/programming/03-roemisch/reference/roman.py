_VALUES = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
           (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]


def to_roman(n: int) -> str:
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("Ganzzahl erwartet")
    if not 1 <= n <= 3999:
        raise ValueError("1 bis 3999")
    out = []
    for value, sym in _VALUES:
        count, n = divmod(n, value)
        out.append(sym * count)
    return "".join(out)

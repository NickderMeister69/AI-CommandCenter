def moving_average(values: list[float], window: int) -> list[float]:
    """Mittelwerte aller vollständigen Fenster der Länge `window`."""
    if window <= 0 or window > len(values):
        raise ValueError("ungültige Fenstergröße")
    return [sum(values[i : i + window]) / window for i in range(len(values) - window + 1)]

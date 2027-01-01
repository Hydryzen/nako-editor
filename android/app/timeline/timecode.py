def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def ruler_label(sec: float, step: float) -> str:
    """Etiqueta de la regla: con pasos menores de 1 s muestra décimas."""
    if step >= 1:
        return fmt_time(round(sec))
    tenths = round(sec * 10)
    return f"{tenths // 600}:{(tenths % 600) / 10:04.1f}"

from PySide6.QtGui import QColor
"""
Paleta visual del Timeline.
Los m?dulos de dibujo importan estas constantes.
"""

# Fondos generales
TIMELINE_BACKGROUND = "#17191C"
RULER_BACKGROUND = "#202328"
RULER_BORDER = "#414B54"

# Regla de tiempo
RULER_MINOR_TICK = "#52616A"
RULER_MAJOR_TICK = "#71838C"
RULER_TEXT = "#DCE5E8"

# Cabecera de pistas
HEADER_BACKGROUND = "#202328"
HEADER_RULER_BACKGROUND = "#252A30"
HEADER_TEXT = "#DCE5E8"

# Separadores
TRACK_SEPARATOR = "#303A42"

# V?deo
VIDEO_LANE_BACKGROUND = "#202328"
VIDEO_LANE_PREVIEW = "#12383F"
VIDEO_ACCENT = "#00D9EE"
VIDEO_TEXT = "#DCE5E8"
VIDEO_SCENE_BACKGROUND = "#17191C"
VIDEO_SCENE_BORDER = "#303A42"

# Audio
AUDIO_LANE_BACKGROUND = "#202328"
AUDIO_ACCENT = "#00A8B8"
AUDIO_TEXT = "#DCE5E8"
AUDIO_SCENE_BACKGROUND = "#17191C"
AUDIO_SCENE_BORDER = "#303A42"

# Clips
CLIP_BACKGROUND = "#252A30"
CLIP_BORDER = "#414B54"
CLIP_SELECTION = "#00D9EE"

# Bloques de audio
AUDIO_CLIP_BACKGROUND = "#12383F"
AUDIO_CLIP_BORDER = "#087F8C"
AUDIO_VOLUME_OVERLAY = (0, 217, 238, 75)
AUDIO_VOLUME_LINE = "#DCE5E8"
AUDIO_WAVEFORM = "#66F7FF"
AUDIO_LABEL = "#DCE5E8"

# Pista de texto
TEXT_CLIP_BACKGROUND = "#12383F"
TEXT_CLIP_BORDER = "#087F8C"
TEXT_CLIP_SELECTED_BORDER = "#66F7FF"
TEXT_CLIP_TEXT = "#EFFFFF"
TEXT_LANE_BACKGROUND = "#202328"
TEXT_ACCENT = "#00D9EE"
TEXT_LANE_TEXT = "#DCE5E8"

# Elementos de interacci?n
PLAYHEAD_FILL = "#EFFFFF"
PLAYHEAD_BORDER = "#00D9EE"
SNAP_COLOR = "#00D9EE"
DROP_PREVIEW_AUDIO = "#00D9EE"
DROP_PREVIEW_VIDEO = "#66F7FF"

# Controles internos
CONTROL_LINE = "#DCE5E8"
def theme_color(role, fallback):
    """Obtiene un color del tema activo o usa el valor predeterminado."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    theme = app.property("nako_theme") if app else None

    if isinstance(theme, dict):
        value = theme.get(role)
        if value:
            return QColor(value)

    return QColor(fallback)


def theme_overlay(role, fallback, alpha=75):
    """Obtiene un color del tema con transparencia."""
    color = theme_color(role, fallback)
    color.setAlpha(alpha)
    return color
def theme_qss(stylesheet):
    """Adapta los colores del QSS del Timeline al tema activo."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    theme = app.property("nako_theme") if app else None

    if not isinstance(theme, dict):
        return stylesheet

    replacements = {
        "#17191C": "background",
        "#414B54": "border",
        "#00A8B8": "accent_dark",
        "#00D9EE": "accent",
        "#66F7FF": "accent_hover",
    }

    for fallback, role in replacements.items():
        value = theme.get(role)
        if value:
            stylesheet = stylesheet.replace(fallback, str(value))

    return stylesheet

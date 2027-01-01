"""Dibujo único del texto: lo usan el preview y la exportación."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QTextOption

DEFAULT_FONT = "Segoe UI"


def make_font(clip) -> QFont:
    font = QFont(clip.font_family or DEFAULT_FONT)
    font.setPixelSize(max(1, round(clip.font_size)))
    return font


def render_text_image(clip) -> QImage:
    """PNG transparente del tamaño de la caja, en píxeles del lienzo."""
    width, height = max(1, round(clip.width)), max(1, round(clip.height))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    option = QTextOption(Qt.AlignmentFlag.AlignCenter)
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setFont(make_font(clip))
    painter.setPen(QColor(clip.color))
    painter.drawText(QRectF(0, 0, width, height), clip.text, option)
    painter.end()
    return image


def canvas_position(clip, canvas_w: int, canvas_h: int):
    """Esquina superior izquierda de la caja (misma convención que Clip)."""
    return (
        (canvas_w - max(1, round(clip.width))) // 2 + round(clip.x),
        (canvas_h - max(1, round(clip.height))) // 2 + round(clip.y),
    )

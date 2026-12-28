from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPen, QColor, QPainter, QFont, QPainterPath, QPolygonF
)
from PySide6.QtWidgets import QToolButton, QPushButton, QApplication, QApplication
from PySide6.QtWidgets import QPushButton
from PySide6.QtGui import QPainter, QColor, QPolygonF, QCursor
from PySide6.QtCore import Qt, QRectF

def theme_color(role, fallback):
    app = QApplication.instance()
    theme = app.property("nako_theme") if app else None

    if isinstance(theme, dict):
        return QColor(theme.get(role, fallback))

    return QColor(fallback)

def theme_color(role, fallback):
    app = QApplication.instance()
    theme = app.property("nako_theme") if app else None

    if isinstance(theme, dict):
        return QColor(theme.get(role, fallback))

    return QColor(fallback)

def draw_icon(painter, kind, cx, cy, color):
    painter.save()
    painter.translate(cx, cy)
    painter.setPen(QPen(color, 1.8))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()

    if kind == "media":
        path.addRoundedRect(QRectF(-10, -8, 20, 16), 2, 2)
        path.moveTo(-4, -4)
        path.lineTo(5, 0)
        path.lineTo(-4, 4)
        path.closeSubpath()
    elif kind == "library":
        path.addRoundedRect(QRectF(-11, -7, 9, 14), 1.5, 1.5)
        path.addRoundedRect(QRectF(2, -7, 9, 14), 1.5, 1.5)
        path.moveTo(-9, 3)
        path.lineTo(-4, 3)
        path.moveTo(4, 3)
        path.lineTo(9, 3)
    elif kind == "templates":
        for x, y in [(-11, -7), (1, -7), (-11, 1), (1, 1)]:
            path.addRoundedRect(QRectF(x, y, 10, 7), 1.5, 1.5)
    elif kind == "text":
        path.moveTo(-10, -5)
        path.lineTo(10, -5)
        path.moveTo(0, -5)
        path.lineTo(0, 8)
    elif kind == "effects":
        path.moveTo(-2, -11)
        for x, y in [(1, -3), (9, 0), (1, 3), (-2, 11), (-5, 3), (-11, 0), (-5, -3)]:
            path.lineTo(x, y)
        path.closeSubpath()
        path.addEllipse(QRectF(5, -10, 5, 5))
    elif kind == "transitions":
        path.moveTo(-11, -6)
        path.lineTo(-11, 7)
        path.lineTo(-1, 0.5)
        path.closeSubpath()
        path.moveTo(11, -6)
        path.lineTo(11, 7)
        path.lineTo(1, 0.5)
        path.closeSubpath()

    painter.drawPath(path)
    painter.restore()


class RailButton(QToolButton):
    def __init__(self, icon_kind: str, label: str):
        super().__init__()
        self.icon_kind = icon_kind
        self.setText(label)
        self.setCheckable(True)
        self.setFixedSize(76, 74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("railButton")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme_color("selected", "#12383F"))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)

            painter.setBrush(theme_color("accent", "#00D9EE"))
            painter.drawRoundedRect(
                QRectF(1, 9, 3, self.height() - 18), 1.5, 1.5
            )

        elif self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme_color("surface_hover", "#123038"))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        cx = self.width() / 2
        color = theme_color("accent_hover", "#66F7FF") if self.isChecked() else theme_color("text_muted", "#84969E")

        draw_icon(painter, self.icon_kind, cx, 24, color)
        painter.setPen(QPen(color))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(
            QRectF(2, 40, self.width() - 4, 32),
            Qt.AlignmentFlag.AlignHCenter
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap,
            self.text()
        )


class PlayButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._playing = False
        self.setObjectName("playButton")

    def set_playing(self, playing: bool):
        if self._playing != playing:
            self._playing = playing
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme_color("play_background", "#FFFFFF"))
        painter.drawEllipse(QRectF(0, 0, 34, 34))
        painter.setBrush(theme_color("play_foreground", "#121020"))

        if self._playing:
            painter.drawRoundedRect(QRectF(11, 11, 12, 12), 2, 2)
        else:
            painter.drawPolygon(QPolygonF([
                QPointF(13, 10),
                QPointF(13, 24),
                QPointF(24, 17)
            ]))

class SeekButton(QPushButton):
    def __init__(self, direction='forward'):
        super().__init__()
        self.setFixedSize(32, 32) # Tamaño compacto
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.direction = direction
        self.setObjectName("seekButton")
        # Estilo base transparente
        self.setStyleSheet("background: transparent; border: none;")

    def enterEvent(self, event):
        self.update() # Redibujar para cambiar color en hover

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        
        # Color: Blanco suave por defecto, blanco puro en hover
        is_hover = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        color = theme_color("text", "#ffffff") if is_hover else theme_color("text_muted", "#aaaaaa")
        painter.setBrush(color)

        if self.direction == 'forward':
            # Icono >> minimalista
            painter.drawPolygon(QPolygonF([
                QPointF(8, 10), QPointF(8, 22), QPointF(15, 16)
            ]))
            painter.drawPolygon(QPolygonF([
                QPointF(17, 10), QPointF(17, 22), QPointF(24, 16)
            ]))
        else: # backward
            # Icono << minimalista
            painter.drawPolygon(QPolygonF([
                QPointF(24, 10), QPointF(24, 22), QPointF(17, 16)
            ]))
            painter.drawPolygon(QPolygonF([
                QPointF(15, 10), QPointF(15, 22), QPointF(8, 16)
            ]))
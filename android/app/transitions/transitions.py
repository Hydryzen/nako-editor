from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPen, QBrush, QColor, QPainter, QFont
from PySide6.QtWidgets import QGraphicsRectItem, QMenu

from timeline.items import CLIP_H, AUDIO_H, AUDIO_LANE_HEIGHT
from timeline.editing import MIN_TRANSITION_DURATION
from transitions.timing import VIDEO_TRANSITIONS

TRANSITION_MIME = "application/x-nako-transition"


class TransitionItem(QGraphicsRectItem):
    """Elemento gráfico independiente para una transición entre dos clips consecutivos."""

    HANDLE_WIDTH = 8.0

    def __init__(self, transition, timeline_view, pps: float):
        super().__init__()
        self.transition = transition
        self.timeline_view = timeline_view
        self.pps = float(pps)

        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton)
        self.setZValue(6)

        self._resize_mode = None
        self._press_scene_x = 0.0
        self._orig_start = 0.0
        self._orig_duration = 0.0

        self.update_geometry()

    def _lane_geometry(self):
        tr = self.transition
        if tr.media_type == "audio":
            audio = self.timeline_view.editing._find_media_item(tr.from_clip_id, "audio")
            lane = 0 if (audio is None or audio.track is None) else max(0, int(audio.track))
            y = self.timeline_view.audio_base_y() + lane * AUDIO_LANE_HEIGHT
            return y, AUDIO_H
        clip = self.timeline_view.editing._find_media_item(tr.from_clip_id, "video")
        track = 0 if clip is None else self.timeline_view.clip_track(clip)
        return self.timeline_view.track_y(track), CLIP_H

    def _cut_time(self):
        clip = self.timeline_view.editing._find_media_item(
            self.transition.from_clip_id, self.transition.media_type
        )
        if clip is None:
            return float(self.transition.timeline_start) + float(self.transition.duration) * 0.5
        return float(clip.timeline_start) + float(clip.duration)

    def update_geometry(self):
        self.pps = float(self.timeline_view.pps)
        y, h = self._lane_geometry()
        tr = self.transition
        x = float(tr.timeline_start) * self.pps
        w = max(8.0, float(tr.duration) * self.pps)
        self.setPos(x, y)
        self.setRect(0, 0, w, h)
        self.update()

    def _edge_at(self, x: float):
        w = self.rect().width()
        edge_w = min(self.HANDLE_WIDTH, max(4.0, w / 3.0))
        if x <= edge_w:
            return "left"
        if x >= w - edge_w:
            return "right"
        return None

    def hoverMoveEvent(self, event):
        if self._edge_at(event.pos().x()):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    def paint(self, painter, option, widget=None):
        r = self.rect()
        is_audio = self.transition.media_type == "audio"

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        fill = QColor(13, 148, 136, 200) if is_audio else QColor(124, 58, 237, 200)
        border = QColor("#5eead4") if is_audio else QColor("#d6b8ff")

        painter.setPen(QPen(border, 1.4))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)

        # Líneas diagonales de cross-dissolve / crossfade
        diag_pen = QPen(QColor(255, 255, 255, 130), 1.2)
        painter.setPen(diag_pen)
        painter.drawLine(QPointF(r.left() + 3, r.bottom() - 3), QPointF(r.right() - 3, r.top() + 3))
        painter.drawLine(QPointF(r.left() + 3, r.top() + 3), QPointF(r.right() - 3, r.bottom() - 3))

        # Divisor vertical en el punto de corte original
        cut_x = max(2.0, min(r.width() - 2.0, (self._cut_time() - float(self.transition.timeline_start)) * self.pps))
        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.drawLine(QPointF(cut_x, 2), QPointF(cut_x, r.height() - 2))

        # Extremos arrastrables
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(255, 255, 255, 220)))
        hw = min(4.0, max(2.0, r.width() / 8.0))
        painter.drawRoundedRect(QRectF(1.5, 4, hw, r.height() - 8), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(r.width() - hw - 1.5, 4, hw, r.height() - 8), 1.5, 1.5)

        # Etiqueta si hay espacio
        if r.width() >= 54:
            label = "Crossfade" if is_audio else VIDEO_TRANSITIONS.get(self.transition.type, "Transición")
            font = QFont("Segoe UI", 8)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            text = painter.fontMetrics().elidedText(
                f"{label} ({self.transition.duration:.2f}s)", Qt.TextElideMode.ElideRight, int(r.width() - 12)
            )
            painter.drawText(r.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignCenter, text)

        if self.isSelected():
            painter.setPen(QPen(QColor("#fde047"), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(1, 1, -1, -1), 4, 4)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.setSelected(True)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        edge = self._edge_at(event.pos().x())
        self.setSelected(True)
        if edge:
            self._resize_mode = edge
            self._press_scene_x = event.scenePos().x()
            self._orig_start = float(self.transition.timeline_start)
            self._orig_duration = float(self.transition.duration)
            history = getattr(self.timeline_view, "history", None)
            if history is not None:
                history.begin_interaction()
            event.accept()
            return

        event.accept()

    def mouseMoveEvent(self, event):
        if not self._resize_mode or self.pps <= 0:
            event.accept()
            return

        delta = (event.scenePos().x() - self._press_scene_x) / self.pps
        self.timeline_view.editing.resize_transition(
            self.transition,
            self._resize_mode,
            delta,
            self._orig_start,
            self._orig_duration,
            min_duration=MIN_TRANSITION_DURATION,
        )
        self.update_geometry()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._resize_mode:
            self._resize_mode = None
            history = getattr(self.timeline_view, "history", None)
            if history is not None:
                history.end_interaction()
            self.timeline_view.refresh()
            self.timeline_view._preview_at_cursor()
        event.accept()

    def contextMenuEvent(self, event):
        self.setSelected(True)
        menu = QMenu()
        type_actions = {}
        if self.transition.media_type == "video":
            submenu = menu.addMenu("Cambiar tipo")
            for key, name in VIDEO_TRANSITIONS.items():
                action = submenu.addAction(name)
                action.setCheckable(True)
                action.setChecked(key == self.transition.type)
                type_actions[action] = key
        delete_action = menu.addAction("Eliminar transición\tSupr")
        chosen = menu.exec(event.screenPos())
        if chosen == delete_action:
            self.timeline_view.delete_selected()
        elif chosen in type_actions:
            self.timeline_view.change_transition_type(self.transition, type_actions[chosen])
        event.accept()
"""Pista de texto de la timeline (estilo Camtasia): encima de las pistas de vídeo."""
from dataclasses import replace
import uuid

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem

TEXT_H = 30.0
TEXT_LANE_H = 36.0
TEXT_GAP = 6.0
EDGE = 7.0
MIN_DURATION = 0.1

from timeline.theme import (
    theme_color,
    TEXT_CLIP_BACKGROUND, TEXT_CLIP_BORDER,
    TEXT_CLIP_SELECTED_BORDER, TEXT_CLIP_TEXT,
    TEXT_LANE_BACKGROUND, TEXT_ACCENT, TEXT_LANE_TEXT,
)



def text_lanes(project) -> int:
    return max((c.track + 1 for c in project.text_clips), default=0)


def text_area_height(project) -> float:
    lanes = text_lanes(project)
    return lanes * TEXT_LANE_H + TEXT_GAP if lanes else 0.0


def text_end(project) -> float:
    return max((c.timeline_start + c.duration for c in project.text_clips), default=0.0)


def free_start(intervals, target, duration) -> float:
    """Inicio libre más cercano a target dentro de una pista."""
    options = [max(0.0, target)]
    for start, end in intervals:
        options += [end, start - duration]
    valid = [s for s in options
             if s >= 0 and all(s + duration <= a + 1e-9 or s >= b - 1e-9 for a, b in intervals)]
    return min(valid, key=lambda s: abs(s - target))


def _neighbors(project, clip, track):
    return [(c.timeline_start, c.timeline_start + c.duration)
            for c in project.text_clips if c is not clip and c.track == track]


class TextTimelineItem(QGraphicsRectItem):
    def __init__(self, clip, view):
        super().__init__()
        self.clip = clip
        self.view = view
        self._drag = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(2)
        self.update_geometry()

    def update_geometry(self):
        view, clip = self.view, self.clip
        lanes = text_lanes(view.project)
        top = view.video_top() - text_area_height(view.project)
        x, y = clip.timeline_start * view.pps, top + (lanes - 1 - clip.track) * TEXT_LANE_H
        width = max(12.0, clip.duration * view.pps)
        if self.pos().x() != x or self.pos().y() != y:
            self.setPos(x, y)
        if self.rect().width() != width:
            self.setRect(0, 0, width, TEXT_H)

    def paint(self, painter, _option, _widget=None):
        rect = self.rect()
        painter.setBrush(QBrush(theme_color('selected', TEXT_CLIP_BACKGROUND)))
        painter.setPen(QPen(theme_color('accent_hover', TEXT_CLIP_SELECTED_BORDER) if self.isSelected() else theme_color('accent_dark', TEXT_CLIP_BORDER), 1.5))
        painter.drawRoundedRect(rect, 4, 4)
        font = QFont()
        font.setPointSize(8)
        painter.setFont(font)
        painter.setPen(theme_color('text', TEXT_CLIP_TEXT))
        label = "T  " + " ".join(self.clip.text.split())
        inner = rect.adjusted(8, 0, -8, 0)
        label = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(inner.width()))
        painter.drawText(inner, Qt.AlignmentFlag.AlignVCenter, label)

    def _mode_at(self, x):
        edge = min(EDGE, self.rect().width() / 3)
        if x <= edge:
            return "left"
        if x >= self.rect().width() - edge:
            return "right"
        return "move"

    def hoverMoveEvent(self, event):
        move = self._mode_at(event.pos().x()) == "move"
        self.setCursor(Qt.CursorShape.OpenHandCursor if move else Qt.CursorShape.SizeHorCursor)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        lanes = text_lanes(self.view.project)
        self._drag = (self._mode_at(event.pos().x()), event.scenePos(),
                      self.clip.timeline_start, self.clip.duration, self.clip.track,
                      lanes, self.view.video_top() - text_area_height(self.view.project))
        event.accept()

    def _snap(self, value, offsets=(0.0,), valid=None):
        """Adaptador en segundos del motor único (timeline/snapping.py)."""
        view, pps = self.view, self.view.pps
        result = view.snap_manager.snap(
            ("text", self.clip.id), value * pps,
            offsets=tuple(o * pps for o in offsets), exclude=(self,),
            validator=None if valid is None else (lambda x: valid(x / pps)),
        )
        return result.x / pps if result.snapped else value

    def mouseMoveEvent(self, event):
        if self._drag is None or self.view.pps <= 0:
            return
        mode, origin, start, duration, track, lanes, top = self._drag
        delta = (event.scenePos().x() - origin.x()) / self.view.pps
        if abs(event.scenePos().x() - origin.x()) < 3 and abs(event.scenePos().y() - origin.y()) < 3:
            return
        clip, project = self.clip, self.view.project
        if mode == "move":
            row = int((event.scenePos().y() - top) // TEXT_LANE_H)
            new_track = max(0, min(lanes - 1, lanes - 1 - row))
            taken = _neighbors(project, clip, new_track)
            target = self._snap(
                start + delta, (0.0, duration),
                lambda s: abs(free_start(taken, s, duration) - s) <= 1e-6,
            )
            clip.timeline_start = free_start(taken, target, duration)
            clip.track = new_track
        elif mode == "left":
            end = start + duration
            limit = max((b for _a, b in _neighbors(project, clip, track) if b <= start + 1e-9), default=0.0)
            target = self._snap(
                start + delta,
                valid=lambda s: limit - 1e-6 <= s <= end - MIN_DURATION + 1e-6,
            )
            new_start = min(max(target, limit, 0.0), end - MIN_DURATION)
            clip.timeline_start, clip.duration = new_start, end - new_start
        else:
            limit = min((a for a, _b in _neighbors(project, clip, track)
                         if a >= start + duration - 1e-9), default=float("inf"))
            target = self._snap(
                start + duration + delta,
                valid=lambda e: start + MIN_DURATION - 1e-6 <= e <= limit + 1e-6,
            )
            new_end = max(min(target, limit), start + MIN_DURATION)
            clip.duration = new_end - start
        self.update_geometry()
        self.update()
        self.view.refresh_cursor()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._drag is None:
            return
        self._drag = None
        self.view.refresh()
        self.view._preview_at_cursor()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            overlay = getattr(self.view, "text_overlay", None)
            if overlay is not None:
                overlay.follow_timeline(self.clip.id, bool(value))
        return super().itemChange(change, value)


def refresh_text_items(view):
    items = getattr(view, "_items_by_text_id", {})
    current = {c.id: c for c in view.project.text_clips}
    for clip_id in [i for i in items if i not in current]:
        view.scene.removeItem(items.pop(clip_id))
    view._items_by_text_id = items
    for clip_id, clip in current.items():
        item = items.get(clip_id)
        if item is None:
            item = items[clip_id] = TextTimelineItem(clip, view)
            view.scene.addItem(item)
        item.clip = clip
        item.update_geometry()
        item.update()


def remove_selected_text(view, selected):
    ids = {i.clip.id for i in selected if isinstance(i, TextTimelineItem)}
    if ids:
        view.project.text_clips = [c for c in view.project.text_clips if c.id not in ids]


def split_text(view, sec, selected) -> bool:
    """Corta los textos seleccionados, o todos si no hay nada seleccionado."""
    chosen = {i.clip.id for i in selected if isinstance(i, TextTimelineItem)}
    if selected and not chosen:
        return False
    did_split = False
    for clip in list(view.project.text_clips):
        offset = sec - clip.timeline_start
        if (selected and clip.id not in chosen) or offset <= 0.001 or clip.duration - offset <= 0.001:
            continue
        right = replace(clip, id=str(uuid.uuid4()), timeline_start=sec, duration=clip.duration - offset)
        clip.duration = offset
        view.project.text_clips.insert(view.project.text_clips.index(clip) + 1, right)
        did_split = True
    return did_split


def draw_text_headers(painter, view, width, height):
    lanes = text_lanes(view.project)
    if not lanes:
        return
    top = view.video_top() - text_area_height(view.project)
    font = QFont()
    font.setPointSize(8)
    painter.setFont(font)
    for row in range(lanes):
        y = view.mapFromScene(0.0, top + row * TEXT_LANE_H).y()
        if y + TEXT_H < 0 or y > height:
            continue
        area = QRectF(0, y, width - 1, TEXT_H)
        painter.fillRect(area, theme_color('panel', TEXT_LANE_BACKGROUND))
        painter.fillRect(QRectF(0, y, 3, TEXT_H), theme_color('accent', TEXT_ACCENT))
        painter.setPen(theme_color('text', TEXT_LANE_TEXT))
        painter.drawText(area.adjusted(10, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter, f"Texto {lanes - row}")

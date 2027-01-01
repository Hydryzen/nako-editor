import math
from typing import Optional
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPainterPath
)
from PySide6.QtWidgets import QGraphicsRectItem, QMenu
from project.models import Clip
from media.media import get_thumb_async, is_image_file
from media.waveform import request_extract, is_ready, get_peaks
from platform_support import edge_width as platform_edge_width

TRACK_Y = 54
CLIP_H = 62
VIDEO_LANE_GAP = 8
VIDEO_LANE_HEIGHT = CLIP_H + VIDEO_LANE_GAP
AUDIO_Y = 128
AUDIO_H = 24
VIDEO_AUDIO_GAP = AUDIO_Y - (TRACK_Y + CLIP_H)

AUDIO_LANE_GAP = 8
AUDIO_LANE_HEIGHT = AUDIO_H + AUDIO_LANE_GAP

from timeline.theme import (
    CLIP_BACKGROUND, CLIP_BORDER, CLIP_SELECTION, AUDIO_CLIP_BACKGROUND, AUDIO_CLIP_BORDER,
    AUDIO_VOLUME_LINE, AUDIO_WAVEFORM, AUDIO_LABEL, CONTROL_LINE, theme_color, theme_overlay,
)


# ────────────────────────────────────────────────────────────
# VIDEO CLIP ITEM
# ────────────────────────────────────────────────────────────

from PySide6.QtCore import QPointF as _QPointF
from timeline.editing import resolve_move_start


class ClipItem(QGraphicsRectItem):

    def __init__(self, clip: Clip, timeline_view, pps: float):
        super().__init__()

        self.clip = clip
        self.timeline_view = timeline_view
        self.pps = pps

        self.audio_item = None

        self.volume = clip.volume
        self._dragging_volume = False
        self._volume_press_offset = 0.0
        self._trim_mode = None
        self._trim_start_x = 0.0
        self._trim_original_start = 0.0
        self._trim_original_in = 0.0
        self._trim_original_out = 0.0
        self._trim_original_width = 0.0
        self._thumb_anchor_in = clip.source_in   # origen de la rejilla de miniaturas
        self._trim_max_source_out: Optional[float] = None
        self._drag_target_track: Optional[int] = None
        self._drag_ref_start: Optional[float] = None
        self._drag_ref_track: Optional[int] = None
        self.setAcceptHoverEvents(True)

        w = max(36.0, clip.duration * pps)
        track = self.timeline_view.clip_track(clip)
        y = self.timeline_view.track_y(track)

        self.setRect(0, 0, w, CLIP_H)
        self.setPos(clip.timeline_start * pps, y)

        self.setBrush(QBrush(QColor(CLIP_BACKGROUND)))
        self.setPen(QPen(QColor(CLIP_BORDER), 1.5))

        self.setFlag(
            QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable,
            True
        )

        self.setFlag(
            QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable,
            True
        )

        self.setFlag(
            QGraphicsRectItem.GraphicsItemFlag.ItemSendsGeometryChanges,
            True
        )

        self.setZValue(2)
        # paint() recibe la zona expuesta y solo pide las miniaturas de esa zona.
        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)

    def _volume_line_y(self):
        r = self.rect()
        return r.bottom() - (self.volume / 2.0) * r.height()

    def _is_volume_hit(self, y: float, tolerance: float = 6.0) -> bool:
        return abs(y - self._volume_line_y()) <= tolerance

    def paint(self, painter, option, widget=None):

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = self.rect()

        painter.setPen(QPen(theme_color('border', CLIP_BORDER), 1.5))
        painter.setBrush(theme_color('surface', CLIP_BACKGROUND))
        painter.drawRoundedRect(r, 6, 6)
        # Thumbnails
        painter.save()

        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        painter.setClipPath(path)

        thumb_h = int(CLIP_H)
        thumb_w = int(thumb_h * 16 / 9)

        # La rejilla se ancla a un punto fijo del medio para que las miniaturas
        # no se desplacen al recortar, y cubre también lo que se alargue.
        offset = (self.clip.source_in - self._thumb_anchor_in) * self.pps
        visible = option.exposedRect.intersected(r)
        first = math.floor((visible.left() + offset) / thumb_w)
        last = math.ceil((visible.right() + offset) / thumb_w)
        still = is_image_file(self.clip.source)   # una imagen: una sola miniatura

        painter.translate(-offset, 0)

        for index in range(first, last):
            x = index * thumb_w
            t = 0.0 if still else max(0.0, self._thumb_anchor_in + x / max(1.0, self.pps))

            pix = get_thumb_async(
                self.clip.source,
                t,
                thumb_w,
                thumb_h,
                self.timeline_view
            )

            if not pix.isNull():
                painter.drawPixmap(x, 0, pix)

        painter.fillRect(
            QRectF(offset, 0, r.width(), r.height()),
            QColor(0, 0, 0, 35)
        )

        painter.restore()

        
        # Volume area and line
        volume_y = self._volume_line_y()

        painter.save()

        # Mantener el relleno dentro de los bordes del clip
        volume_path = QPainterPath()
        volume_path.addRoundedRect(r, 6, 6)
        painter.setClipPath(volume_path)

        # Relleno translúcido debajo de la línea
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme_overlay('accent', '#00D9EE', 75))

        painter.drawRect(
            QRectF(
                2,
                volume_y,
                r.width() - 4,
                r.bottom() - volume_y
            )
        )

        # Línea de volumen
        painter.setPen(QPen(theme_color('text', CONTROL_LINE), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.drawLine(
            QPointF(4, volume_y),
            QPointF(r.right() - 4, volume_y)
        )

        painter.restore()

        # Speaker badge
        bx = r.width() / 2 - 12
        by = r.height() / 2 - 12

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 165))

        painter.drawRoundedRect(
            QRectF(bx, by, 24, 24),
            6,
            6
        )

        painter.setPen(
            QPen(theme_color('text', CONTROL_LINE), 1.5)
        )

        painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.drawLine(
            QPointF(bx + 8, by + 10),
            QPointF(bx + 8, by + 15)
        )

        painter.drawLine(
            QPointF(bx + 11, by + 8),
            QPointF(bx + 11, by + 17)
        )

        painter.drawLine(
            QPointF(bx + 14, by + 11),
            QPointF(bx + 14, by + 14)
        )

        painter.drawArc(
            QRectF(bx + 14, by + 8, 6, 9),
            -45 * 16,
            90 * 16
        )

        # Indicador de efectos activos
        if any(e.get("enabled", True) for e in self.clip.effects) and r.width() >= 30:
            badge = QRectF(r.right() - 24, r.top() + 3, 20, 13)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme_color('accent', '#00D9EE'))
            painter.drawRoundedRect(badge, 3, 3)
            painter.setPen(QColor('#101719'))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, 'fx')

        # Selection
        if self.isSelected():

            painter.setPen(
                QPen(theme_color('accent', CLIP_SELECTION), 2)
            )

            painter.setBrush(Qt.BrushStyle.NoBrush)

            painter.drawRoundedRect(
                r.adjusted(1, 1, -1, -1),
                6,
                6
            )

    def _edge_at(self, x):
        edge_width = platform_edge_width(8.0, self.rect().width())

        if x <= edge_width:
            return "left"

        if x >= self.rect().width() - edge_width:
            return "right"

        return None

    def hoverMoveEvent(self, event):
        edge = self._edge_at(event.pos().x())

        if edge:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif (
            self.isSelected()
            and self._is_volume_hit(event.pos().y())
        ):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    # Mouse press
    def itemChange(self, change, value):
        if (
            change == QGraphicsRectItem.GraphicsItemChange.ItemPositionChange
            and not getattr(self.timeline_view, "_updating_items", False)
            and self._trim_mode is None
            and not self._dragging_volume
            and self.timeline_view.pps > 0
        ):
            pos = _QPointF(value)
            pps = self.timeline_view.pps

            if getattr(self.timeline_view, "_ripple_active", False):
                track = self.timeline_view.clip_track(self.clip)
                snapped_y = self.timeline_view.track_y(track)
                min_start = getattr(
                    self.timeline_view,
                    "_ripple_min_start",
                    None,
                )
                if min_start is None:
                    min_start, _ = self.timeline_view.editing.trim_bounds(self.clip)
                valid_start = max(min_start, pos.x() / pps)
                return _QPointF(valid_start * pps, snapped_y)

            track = self.timeline_view.track_for_y(pos.y())
            snapped_y = self.timeline_view.track_y(track)
            ref_track = (
                self._drag_ref_track
                if self._drag_ref_track is not None
                else self.timeline_view.clip_track(self.clip)
            )
            ref_start = (
                self._drag_ref_start
                if (self._drag_ref_start is not None and track == ref_track)
                else (self.clip.timeline_start if track == ref_track else None)
            )
            intervals = self.timeline_view.editing.clip_intervals(
                track, exclude_ids={self.clip.id}
            )
            target_start = max(0.0, pos.x() / pps)
            valid_start = resolve_move_start(
                intervals,
                target_start,
                self.clip.duration,
                ref_start=ref_start,
            )
            self._drag_ref_start = valid_start
            self._drag_ref_track = track
            return _QPointF(valid_start * pps, snapped_y)

        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        edge = self._edge_at(event.pos().x())

        if edge and event.button() == Qt.MouseButton.LeftButton:
            self._trim_mode = edge
            self._trim_start_x = event.scenePos().x()

            self._trim_original_start = self.clip.timeline_start
            self._trim_original_in = self.clip.source_in
            self._trim_original_out = self.clip.source_out
            self._trim_original_width = self.rect().width()
            self._trim_max_source_out = self.timeline_view.clip_max_source_out(
                self.clip
            )

            event.accept()
            return

        # Ajuste de volumen directo solo si el clip ya est? seleccionado
        if (
            self.isSelected()
            and event.button() == Qt.MouseButton.LeftButton
            and self._is_volume_hit(event.pos().y())
        ):
            self._dragging_volume = True
            self._volume_press_offset = event.pos().y() - self._volume_line_y()
            event.accept()
            return

        self._drag_ref_start = self.clip.timeline_start
        self._drag_ref_track = self.timeline_view.clip_track(self.clip)
        self.timeline_view._dragged_clip_id = self.clip.id

        super().mousePressEvent(event)

        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.timeline_view.begin_ripple(self)
        else:
            self.timeline_view.begin_group_drag(self)

    # Mouse move
    def mouseMoveEvent(self, event):

        if self._trim_mode:

            delta = (
                event.scenePos().x() - self._trim_start_x
            ) / self.pps

            self.timeline_view.editing.trim_clip(
                self.clip,
                self._trim_mode,
                delta,
                self._trim_original_start,
                self._trim_original_in,
                self._trim_original_out,
                min_duration=0.1,
                max_source_out=self._trim_max_source_out,
            )

            if self._trim_mode == "left":
                self.setPos(
                    self.clip.timeline_start * self.pps,
                    self.pos().y()
                )

            self.setRect(
                0,
                0,
                max(1.0, self.clip.duration * self.pps),
                CLIP_H
            )

            self.update()
            event.accept()
            return

        if self._dragging_volume:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._dragging_volume = False
                self._volume_press_offset = 0.0
                event.accept()
                return

            r = self.rect()
            if r.height() > 0:
                target_y = event.pos().y() - self._volume_press_offset
                new_volume = 2.0 * (
                    (r.bottom() - target_y) / r.height()
                )
                prev_volume = self.volume
                self.volume = max(0.0, min(2.0, new_volume))
                self.clip.volume = self.volume
                if self.volume != prev_volume:
                    timeline = self.timeline_view
                    if timeline is None and self.scene():
                        views = self.scene().views()
                        timeline = views[0] if views else None
                    callback = getattr(timeline, "_on_audio_volume_changed", None)
                    if callable(callback):
                        callback(
                            self.clip,
                            getattr(self.clip, "id", None),
                            self.volume,
                            is_video_clip=True,
                        )
                self.update()

            event.accept()
            return

        is_group = (
            not getattr(self.timeline_view, "_ripple_active", False)
            and self.timeline_view.has_group_drag(self.clip.id)
        )
        if is_group:
            prev_updating = self.timeline_view._updating_items
            self.timeline_view._updating_items = True
            try:
                super().mouseMoveEvent(event)
            finally:
                self.timeline_view._updating_items = prev_updating
            target_track = self.timeline_view.apply_group_drag(self)
            self.timeline_view.snap_clip(self, track_index=target_track)
            self.timeline_view.refresh_cursor()
            return

        super().mouseMoveEvent(event)

        if getattr(self.timeline_view, "_ripple_active", False):
            locked_y = self.timeline_view.track_y(
                self.timeline_view.clip_track(self.clip)
            )
            if abs(self.pos().y() - locked_y) > 0.5:
                self.setPos(self.pos().x(), locked_y)
            self._drag_target_track = None
            self.timeline_view.set_drag_preview_track(None)
            target_track = self.timeline_view.clip_track(self.clip)
        else:
            snapped_track = self.timeline_view.track_for_y(self.pos().y())
            self.timeline_view.set_drag_preview_track(snapped_track)
            snapped_y = self.timeline_view.track_y(snapped_track)
            if abs(self.pos().y() - snapped_y) > 0.5:
                self.setPos(self.pos().x(), snapped_y)
            self._drag_target_track = snapped_track
            target_track = snapped_track

        self.timeline_view.snap_clip(self, track_index=target_track)

        if getattr(self.timeline_view, "_ripple_active", False):
            self.timeline_view.update_ripple(self)

        self.timeline_view.refresh_cursor()

    # Mouse release
    def mouseReleaseEvent(self, event):

        if self._trim_mode:

            self._trim_mode = None
            self._trim_max_source_out = None

            self.timeline_view.refresh()

            event.accept()
            return

        if self._dragging_volume:

            self._dragging_volume = False
            self._volume_press_offset = 0.0
            event.accept()
            return

        super().mouseReleaseEvent(event)

        if self.timeline_view.snap_line is not None:
            self.timeline_view.snap_line.setVisible(False)

        was_ripple = getattr(
            self.timeline_view,
            "_ripple_active",
            False
        )

        if not was_ripple and self.timeline_view.has_group_drag(self.clip.id):
            self.timeline_view.commit_group_drag()
            self._drag_target_track = None
            self._drag_ref_start = None
            self._drag_ref_track = None
            self.timeline_view.set_drag_preview_track(None)
            self.timeline_view.refresh()
            return

        target_start = (
            max(0.0, self.pos().x() / self.pps)
            if self.pps > 0
            else self.clip.timeline_start
        )

        if not was_ripple:
            new_track = (
                self._drag_target_track
                if self._drag_target_track is not None
                else self.timeline_view.track_for_y(self.pos().y())
            )
            self.timeline_view.editing.move_clip(
                self.clip,
                target_start,
                target_track=new_track,
                ref_start=self._drag_ref_start,
            )
        else:
            exclude = set(getattr(self.timeline_view, "_ripple_snapshot", {}).keys())
            self.timeline_view.editing.move_clip(
                self.clip,
                target_start,
                target_track=self.timeline_view.clip_track(self.clip),
                ref_start=self._drag_ref_start,
                exclude_ids=exclude,
            )

        self._drag_target_track = None
        self._drag_ref_start = None
        self._drag_ref_track = None
        self.timeline_view.set_drag_preview_track(None)
        self.timeline_view.end_ripple()

        if not was_ripple:
            track = self.timeline_view.clip_track(self.clip)
            if self.timeline_view.is_magnetic(track):
                self.timeline_view._magnetize_track(track)
            self.timeline_view.refresh()

    def contextMenuEvent(self, event):

        menu = QMenu()

        self.timeline_view.history.add_menu_actions(menu)
        menu.addSeparator()
        separate_audio_action = menu.addAction("Separar audio")

        if self.clip.audio_detached:

            separate_audio_action.setEnabled(False)
            separate_audio_action.setText("Audio ya separado")

        action = menu.exec(event.screenPos())

        if action == separate_audio_action:
            self.timeline_view.separate_audio(self.clip)


# ────────────────────────────────────────────────────────────
# AUDIO BLOCK ITEM
# ────────────────────────────────────────────────────────────

class AudioBlockItem(QGraphicsRectItem):

    def __init__(
        self,
        start: float,
        dur: float,
        pps: float,
        label: str,
        clip_id=None,
        audio_clip_id=None,
        y=AUDIO_Y,
        track_index: Optional[int] = None,
        source: Optional[str] = None,
        source_in: float = 0.0,
        source_out: Optional[float] = None,
        audio_clip=None,
    ):

        super().__init__()

        self.pps = pps
        self.clip_id = clip_id
        self.audio_clip_id = audio_clip_id
        self.track_index = track_index

        self.audio_clip = audio_clip
        self.volume = audio_clip.volume if audio_clip else 1.0
        self._dragging_volume = False
        self._volume_press_offset = 0.0

        self.source = source
        self.source_in = source_in

        self.source_out = (
            source_out
            if source_out is not None
            else source_in + dur
        )

        self._trim_mode = None
        self._trim_start_x = 0.0
        self._trim_original_start = 0.0
        self._trim_original_in = 0.0
        self._trim_original_out = 0.0
        self._trim_max_source_out: Optional[float] = None
        self._drag_ref_start: Optional[float] = None
        self._drag_ref_track: Optional[int] = None

        self._peaks = None
        self._peaks_bucket_count = None

        min_w = 4.0 if audio_clip_id else 30.0
        w = max(min_w, dur * pps)

        self.setRect(0, 0, w, AUDIO_H)
        self.setPos(start * pps, y)

        self.label = label

        self.setBrush(QBrush(QColor(AUDIO_CLIP_BACKGROUND)))
        self.setPen(QPen(QColor(AUDIO_CLIP_BORDER), 1))

        self.setZValue(2)

        if self.audio_clip_id:

            self.setAcceptHoverEvents(True)
            self.setFlags(
                QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable |
                QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable |
                QGraphicsRectItem.GraphicsItemFlag.ItemSendsGeometryChanges
            )

        else:

            self.setFlag(
                QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable
            )

    def invalidate_peaks(self):

        self._peaks = None
        self._peaks_bucket_count = None

        self.update()

    def update_source_range(self, source_in: float, source_out: float):

        self.source_in = source_in
        self.source_out = source_out

        self._peaks = None
        self._peaks_bucket_count = None

        self.update()

    def _compute_peaks(self, num_buckets: int):

        if (
            self._peaks is not None
            and self._peaks_bucket_count == num_buckets
        ):
            return self._peaks

        if not self.source:
            return []

        if not is_ready(self.source):

            request_extract(self.source)
            return []

        peaks = get_peaks(
            self.source,
            num_buckets,
            self.source_in,
            self.source_out
        )

        self._peaks = peaks
        self._peaks_bucket_count = num_buckets

        return peaks

    def _volume_line_y(self) -> float:
        r = self.rect()
        return r.bottom() - (self.volume / 2.0) * r.height()

    def _is_volume_hit(self, y: float, tolerance: float = 5.0) -> bool:
        if not self.audio_clip_id or self.audio_clip is None:
            return False
        return abs(y - self._volume_line_y()) <= tolerance

    def _edge_at(self, x: float):
        if not self.audio_clip_id or self.audio_clip is None:
            return None
        edge_width = platform_edge_width(
            min(8.0, max(3.0, self.rect().width() / 4.0)), self.rect().width())
        if x <= edge_width:
            return "left"
        if x >= self.rect().width() - edge_width:
            return "right"
        return None

    def hoverMoveEvent(self, event):
        if self._edge_at(event.pos().x()):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif (
            self.isSelected()
            and self._is_volume_hit(event.pos().y())
        ):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    def itemChange(self, change, value):
        if (
            change == QGraphicsRectItem.GraphicsItemChange.ItemPositionChange
            and self.audio_clip_id
            and self.audio_clip is not None
            and self._trim_mode is None
            and not self._dragging_volume
        ):
            views = self.scene().views() if self.scene() else []
            timeline = views[0] if views else None
            if (
                timeline is not None
                and not getattr(timeline, "_updating_items", False)
                and timeline.pps > 0
            ):
                pos = _QPointF(value)
                pps = timeline.pps
                base_audio_y = timeline.audio_base_y()
                lane = max(0, round((pos.y() - base_audio_y) / AUDIO_LANE_HEIGHT))
                snapped_y = base_audio_y + lane * AUDIO_LANE_HEIGHT
                cur_track = (
                    self.audio_clip.track
                    if self.audio_clip.track is not None
                    else 0
                )
                ref_track = (
                    self._drag_ref_track
                    if self._drag_ref_track is not None
                    else cur_track
                )
                ref_start = (
                    self._drag_ref_start
                    if (self._drag_ref_start is not None and lane == ref_track)
                    else (self.audio_clip.timeline_start if lane == ref_track else None)
                )
                intervals = timeline.editing.audio_intervals(
                    lane, exclude_ids={self.audio_clip.id}
                )
                target_start = max(0.0, pos.x() / pps)
                valid_start = resolve_move_start(
                    intervals,
                    target_start,
                    self.audio_clip.duration,
                    ref_start=ref_start,
                )
                self._drag_ref_start = valid_start
                self._drag_ref_track = lane
                return _QPointF(valid_start * pps, snapped_y)

        return super().itemChange(change, value)

    def mousePressEvent(self, event):

        if self.audio_clip_id and self.audio_clip is not None:

            edge = self._edge_at(event.pos().x())

            if edge and event.button() == Qt.MouseButton.LeftButton:
                views = self.scene().views() if self.scene() else []
                timeline = views[0] if views else None
                self._trim_mode = edge
                self._trim_start_x = event.scenePos().x()
                self._trim_original_start = self.audio_clip.timeline_start
                self._trim_original_in = self.audio_clip.source_in
                self._trim_original_out = self.audio_clip.source_out
                self._trim_max_source_out = (
                    timeline.clip_max_source_out(self.audio_clip)
                    if timeline is not None
                    else None
                )
                event.accept()
                return

            if (
                self.isSelected()
                and event.button() == Qt.MouseButton.LeftButton
                and self._is_volume_hit(event.pos().y())
            ):
                self._dragging_volume = True
                self._volume_press_offset = event.pos().y() - self._volume_line_y()
                event.accept()
                return

            self._drag_ref_start = self.audio_clip.timeline_start
            self._drag_ref_track = (
                self.audio_clip.track
                if self.audio_clip.track is not None
                else 0
            )

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):

        if self._trim_mode and self.audio_clip is not None:
            views = self.scene().views() if self.scene() else []
            timeline = views[0] if views else None
            if timeline is not None and timeline.pps > 0:
                pps = timeline.pps
                self.pps = pps
                delta = (
                    event.scenePos().x() - self._trim_start_x
                ) / pps
                timeline.editing.trim_clip(
                    self.audio_clip,
                    self._trim_mode,
                    delta,
                    self._trim_original_start,
                    self._trim_original_in,
                    self._trim_original_out,
                    min_duration=0.1,
                    max_source_out=self._trim_max_source_out,
                )
                if self._trim_mode == "left":
                    self.setPos(
                        self.audio_clip.timeline_start * pps,
                        self.pos().y()
                    )
                self.setRect(
                    0,
                    0,
                    max(4.0, self.audio_clip.duration * pps),
                    AUDIO_H
                )
                self.update_source_range(
                    self.audio_clip.source_in,
                    self.audio_clip.source_out
                )
                timeline.refresh_cursor()
            event.accept()
            return

        if self._dragging_volume:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._dragging_volume = False
                self._volume_press_offset = 0.0
                event.accept()
                return

            r = self.rect()
            if r.height() > 0:
                target_y = event.pos().y() - self._volume_press_offset
                new_volume = 2.0 * (
                    (r.bottom() - target_y) / r.height()
                )
                prev_volume = self.volume
                self.volume = max(
                    0.0,
                    min(2.0, new_volume)
                )
                if self.audio_clip is not None:
                    self.audio_clip.volume = self.volume
                    if self.volume != prev_volume:
                        views = self.scene().views() if self.scene() else []
                        timeline = views[0] if views else None
                        callback = getattr(timeline, "_on_audio_volume_changed", None)
                        if callable(callback):
                            callback(self.audio_clip, self.audio_clip_id, self.volume)
                self.update()

            event.accept()
            return

        super().mouseMoveEvent(event)

        if not self.audio_clip_id:
            return

        views = self.scene().views() if self.scene() else []

        if not views:
            return

        timeline = views[0]

        timeline.snap_audio(self, event)

        y = self.pos().y()
        base_audio_y = timeline.audio_base_y()

        snapped_lane = max(
            0,
            round((y - base_audio_y) / AUDIO_LANE_HEIGHT)
        )

        snapped_y = (
            base_audio_y + snapped_lane * AUDIO_LANE_HEIGHT
        )

        if abs(self.pos().y() - snapped_y) > 0.5:

            self.setPos(
                self.pos().x(),
                snapped_y
            )

        timeline.refresh_cursor()

    def mouseReleaseEvent(self, event):

        if self._trim_mode:

            self._trim_mode = None
            self._trim_max_source_out = None
            views = self.scene().views() if self.scene() else []
            if views:
                views[0].refresh()
            event.accept()
            return

        if self._dragging_volume:

            self._dragging_volume = False
            self._volume_press_offset = 0.0
            event.accept()
            return

        self._drag_ref_start = None
        self._drag_ref_track = None
        super().mouseReleaseEvent(event)

    def paint(self, painter, option, widget=None):

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = self.rect()

        painter.setBrush(theme_color('selected', AUDIO_CLIP_BACKGROUND))
        painter.setPen(QPen(theme_color('accent_dark', AUDIO_CLIP_BORDER), 1.5))

        painter.drawRoundedRect(r, 5, 5)

        # Waveform
        num_buckets = min(
            300,
            max(20, int(r.width() / 3))
        )

        peaks = self._compute_peaks(num_buckets)

        has_waveform = (
            bool(peaks)
            and any(p > 0.01 for p in peaks)
        )

        if has_waveform:

            painter.save()

            clip_path = QPainterPath()
            clip_path.addRoundedRect(r, 5, 5)

            painter.setClipPath(clip_path)

            center_y = r.center().y()
            max_h = r.height() * 0.75
            bar_w = r.width() / len(peaks)

            wave_pen = QPen(
                theme_color('accent_hover', AUDIO_WAVEFORM),
                max(1.0, bar_w * 0.6)
            )

            painter.setPen(wave_pen)

            for i, peak in enumerate(peaks):

                x = r.left() + (i + 0.5) * bar_w
                h = max(1.0, peak * max_h / 2)

                painter.drawLine(
                    QPointF(x, center_y - h),
                    QPointF(x, center_y + h)
                )

            painter.restore()

        # Independent audio volume line
        if self.audio_clip_id:

            volume_y = self._volume_line_y()

            painter.setPen(
                QPen(theme_color('text', AUDIO_VOLUME_LINE), 2)
            )

            painter.drawLine(
                QPointF(r.left() + 2, volume_y),
                QPointF(r.right() - 2, volume_y)
            )

        # Label
        if self.label:

            lw = min(r.width() - 8, 92)

            if lw > 20:

                label_rect = QRectF(
                    r.left() + 4,
                    r.top() + 2,
                    lw,
                    14
                )

                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, 130))

                painter.drawRoundedRect(
                    label_rect,
                    3,
                    3
                )

                painter.setPen(
                    QPen(theme_color('text', AUDIO_LABEL))
                )

                painter.setFont(
                    QFont("Segoe UI", 7)
                )

                painter.drawText(
                    label_rect,
                    Qt.AlignmentFlag.AlignCenter,
                    self.label
                )

        # Selection
        if self.isSelected():

            painter.setPen(
                QPen(theme_color('accent', CLIP_SELECTION), 2)
            )

            painter.setBrush(Qt.BrushStyle.NoBrush)

            painter.drawRoundedRect(
                r.adjusted(1, 1, -1, -1),
                5,
                5
            )

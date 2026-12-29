from __future__ import annotations
from timeline.text_track import (
    TextTimelineItem, draw_text_headers, refresh_text_items, remove_selected_text,
    split_text, text_area_height, text_end,
)
import copy
import uuid
import os
import json
from pathlib import Path
from typing import Optional
from PySide6.QtCore import Qt, QRectF, QPointF, QEvent
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPolygonF, QPainterPath, QKeySequence
)
from PySide6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsLineItem,
    QGraphicsRectItem, QMenu, QWidget
)
from project.models import Clip, AudioClip
from transitions.transitions import TransitionItem, TRANSITION_MIME
from timeline.items import (
    ClipItem, AudioBlockItem,
    TRACK_Y, CLIP_H, VIDEO_LANE_HEIGHT, VIDEO_AUDIO_GAP,
    AUDIO_Y, AUDIO_H,
    AUDIO_LANE_HEIGHT, AUDIO_LANE_GAP,
)
from timeline.editing import TimelineEditing, EPS, has_overlap, same_track_bounds
from timeline.timecode import fmt_time
from project.history import History, State, recorded, restore_model, snapshot_model
from media.media import probe_info, cache_thumbnail, is_image_file

from timeline.theme import (
    RULER_BACKGROUND, RULER_BORDER, RULER_MINOR_TICK,
    RULER_MAJOR_TICK, RULER_TEXT, SNAP_COLOR,
    HEADER_BACKGROUND, HEADER_RULER_BACKGROUND, HEADER_TEXT,
    TRACK_SEPARATOR,
    VIDEO_LANE_BACKGROUND, VIDEO_LANE_PREVIEW, VIDEO_ACCENT, VIDEO_TEXT,
    AUDIO_LANE_BACKGROUND, AUDIO_ACCENT, AUDIO_TEXT,
    TIMELINE_BACKGROUND, PLAYHEAD_FILL, PLAYHEAD_BORDER,
    DROP_PREVIEW_AUDIO, DROP_PREVIEW_VIDEO,
    VIDEO_SCENE_BACKGROUND, VIDEO_SCENE_BORDER,
    AUDIO_SCENE_BACKGROUND, AUDIO_SCENE_BORDER,
    theme_color, theme_overlay, theme_qss,
)


PPS_DEFAULT = 50
RULER_H = 24
TRACK_HEADER_WIDTH = 96


class _PlayheadItem(QGraphicsRectItem):
    """Cyan playhead with a Camtasia-inspired ruler handle."""

    def boundingRect(self):
        r = self.rect()
        return QRectF(
            -8,
            -RULER_H,
            18,
            r.height() + RULER_H
        )

    def shape(self):
        path = QPainterPath()
        path.addRect(self.rect())

        cx = self.rect().center().x()
        head = QPolygonF([
            QPointF(cx - 7, -RULER_H),
            QPointF(cx + 7, -RULER_H),
            QPointF(cx + 7, -10),
            QPointF(cx, 0),
            QPointF(cx - 7, -10),
        ])

        path.addPolygon(head)
        return path

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = self.rect()
        cx = r.center().x()

        # Soft cyan glow around the vertical line.
        for width, alpha in ((8, 28), (5, 65), (3, 110)):
            pen = QPen(theme_overlay('accent', '#00D9EE', alpha), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(
                QPointF(cx, 0),
                QPointF(cx, r.bottom())
            )

        # Main playhead line.
        painter.setPen(QPen(theme_color('accent', '#00D9EE'), 2))
        painter.drawLine(
            QPointF(cx, 0),
            QPointF(cx, r.bottom())
        )

        # Ruler handle.
        head = QPolygonF([
            QPointF(cx - 7, -RULER_H),
            QPointF(cx + 7, -RULER_H),
            QPointF(cx + 7, -10),
            QPointF(cx, 0),
            QPointF(cx - 7, -10),
        ])

        painter.setBrush(theme_color('accent_hover', '#66F7FF'))
        painter.setPen(QPen(theme_color('accent_text', '#101719'), 1.2))
        painter.drawPolygon(head)

        painter.restore()

class _RulerItem(QGraphicsRectItem):
    def __init__(self, timeline_view: "TimelineView"):
        super().__init__(0, 0, 1, RULER_H)
        self.timeline_view = timeline_view
        self.setBrush(QBrush(theme_color('panel', RULER_BACKGROUND)))
        self.setPen(QPen(theme_color('border', RULER_BORDER), 1))
        self.setZValue(5)

    def paint(self, painter, option, widget=None):
        r = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(r, theme_color('panel', RULER_BACKGROUND))

        painter.setPen(QPen(theme_color('border', RULER_BORDER), 1))
        painter.drawLine(QPointF(r.left(), r.bottom()),
                         QPointF(r.right(), r.bottom()))

        pps = self.timeline_view.pps
        effective_pps = pps
        if pps <= 0 or effective_pps <= 0:
            return

        major = 600.0
        for step in (0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 300.0):
            if step * effective_pps >= 100:
                major = step
                break
        minor = major / 5.0

        painter.setFont(QFont("Segoe UI", 7))
        left, right = r.left(), r.right()

        t = max(0.0, (int(left / (pps * minor))) * minor)
        while t * pps <= right:
            x = t * pps
            if x >= left:
                painter.setPen(QPen(theme_color('text_muted', RULER_MINOR_TICK), 1))
                painter.drawLine(QPointF(x, r.bottom() - 4),
                                 QPointF(x, r.bottom()))
            t += minor

        t = max(0.0, (int(left / (pps * major))) * major)
        while t * pps <= right:
            x = t * pps
            if x >= left:
                painter.setPen(QPen(theme_color('text_muted', RULER_MAJOR_TICK), 1))
                painter.drawLine(QPointF(x, 0), QPointF(x, r.bottom()))
                painter.setPen(QPen(theme_color('text', RULER_TEXT)))
                painter.drawText(QRectF(x + 3, 2, 60, RULER_H - 4),
                                 Qt.AlignmentFlag.AlignLeft |
                                 Qt.AlignmentFlag.AlignVCenter,
                                 fmt_time(t))
            t += major

        if self.timeline_view.snap_line.isVisible():
            sx = self.timeline_view.snap_line.line().x1()
            painter.setBrush(QBrush(theme_color('accent', SNAP_COLOR)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(QPolygonF([
                QPointF(sx, RULER_H),
                QPointF(sx - 5, RULER_H + 8),
                QPointF(sx + 5, RULER_H + 8),
            ]))


class _TrackHeaderWidget(QWidget):
    def __init__(self, timeline_view: "TimelineView"):
        super().__init__(timeline_view)
        self.timeline_view = timeline_view
        self.setFixedWidth(TRACK_HEADER_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def paintEvent(self, event):
        tv = self.timeline_view
        w = self.width()
        h = self.height()

        painter = QPainter(self)
        painter.fillRect(0, 0, w, h, theme_color('panel', HEADER_BACKGROUND))

        ruler_y = tv.mapFromScene(QPointF(0.0, 0.0)).y()
        if ruler_y + RULER_H >= 0 and ruler_y <= h:
            corner_rect = QRectF(0, ruler_y, w - 1, RULER_H)
            painter.fillRect(corner_rect, theme_color('surface', HEADER_RULER_BACKGROUND))
            painter.setPen(theme_color('text', HEADER_TEXT))
            font = QFont()
            font.setPointSize(8)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                corner_rect.adjusted(10, 0, -6, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "PISTAS",
            )
            painter.setPen(QPen(theme_color('border_subtle', TRACK_SEPARATOR), 1))
            painter.drawLine(0, int(ruler_y + RULER_H), w - 1, int(ruler_y + RULER_H))

        video_font = QFont()
        video_font.setPointSize(9)
        video_font.setBold(True)
        base_video_count = tv.base_video_lane_count()

        for i in range(tv.video_lane_count()):
            vy = tv.mapFromScene(QPointF(0.0, tv.track_y(i))).y()
            if vy + CLIP_H < 0 or vy > h:
                continue
            row = QRectF(0, vy, w - 1, CLIP_H)
            is_preview = (
                tv._drag_preview_track is not None
                and i == tv._drag_preview_track
                and i >= base_video_count
            )
            bg = theme_color('selected', VIDEO_LANE_PREVIEW) if is_preview else theme_color('panel', VIDEO_LANE_BACKGROUND)
            painter.fillRect(row, bg)
            painter.fillRect(QRectF(0, vy, 3, CLIP_H), theme_color('accent', VIDEO_ACCENT))
            painter.setPen(QPen(theme_color('border_subtle', TRACK_SEPARATOR), 1))
            painter.drawLine(0, int(vy + CLIP_H), w - 1, int(vy + CLIP_H))
            painter.setFont(video_font)
            painter.setPen(theme_color('text', VIDEO_TEXT))
            painter.drawText(
                row.adjusted(10, 0, -6, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"Pista {i + 1}",
            )

        draw_text_headers(painter, tv, w, h)

        audio_font = QFont()
        audio_font.setPointSize(8)
        audio_base = tv.audio_base_y()
        for j_idx in range(tv.lane_count()):
            vy = tv.mapFromScene(QPointF(0.0, audio_base + j_idx * AUDIO_LANE_HEIGHT)).y()
            if vy + AUDIO_H < 0 or vy > h:
                continue
            row = QRectF(0, vy, w - 1, AUDIO_H)
            painter.fillRect(row, theme_color('panel', AUDIO_LANE_BACKGROUND))
            painter.fillRect(QRectF(0, vy, 3, AUDIO_H), theme_color('accent_dark', AUDIO_ACCENT))
            painter.setPen(QPen(theme_color('border_subtle', TRACK_SEPARATOR), 1))
            painter.drawLine(0, int(vy + AUDIO_H), w - 1, int(vy + AUDIO_H))
            painter.setFont(audio_font)
            painter.setPen(theme_color('text', AUDIO_TEXT))
            painter.drawText(
                row.adjusted(10, 0, -6, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"Audio {j_idx + 1}",
            )

        painter.setPen(QPen(theme_color('border_subtle', TRACK_SEPARATOR), 1))
        painter.drawLine(w - 1, 0, w - 1, h)
        painter.end()


class TimelineView(QGraphicsView):
    def __init__(self, project, preview, on_cursor_moved, preview_clip_at):
        super().__init__()

        self.setObjectName("timelineView")
        style_path = Path(__file__).with_name("timeline.qss")
        self.setStyleSheet(theme_qss(style_path.read_text(encoding="utf-8")))

        self.project = project
        self.editing = TimelineEditing(project)
        self.editing.max_out_fn = self.clip_max_source_out
        self.history = History(self._capture_state, self._apply_state, self)
        self.on_history_applied = None
        if preview is not None:
            preview.history = self.history
        self.preview = preview
        self.on_cursor_moved = on_cursor_moved
        self.preview_clip_at = preview_clip_at

        self._pps = float(PPS_DEFAULT)
        self.cursor_x = 0.0
        self._scrubbing = False
        self._updating_items = False
        self._media_duration_cache: dict[str, Optional[float]] = {}
        self._dragged_clip_id: Optional[str] = None
        self._drag_preview_track: Optional[int] = None

        self._magnetic_tracks: dict[int, bool] = {}

        self._items_by_clip_id: dict[str, ClipItem] = {}
        self._items_by_audio_id: dict[str, AudioBlockItem] = {}
        self._clip_audio_by_id: dict[str, AudioBlockItem] = {}
        self._items_by_transition_id: dict[str, TransitionItem] = {}
        self._drop_cut_preview = None

        self._ripple_active = False
        self._ripple_snapshot: dict[str, float] = {}
        self._ripple_base_x = 0.0
        self._ripple_moved_orig_start = 0.0
        self._ripple_min_start = 0.0
        self._group_drag: Optional[dict[str, tuple[float, int]]] = None
        self._group_drag_lead_id: Optional[str] = None
        self._group_drag_ref_dt = 0.0
        self._group_drag_ref_dtrack = 0

        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setAlignment(
            Qt.AlignmentFlag.AlignLeft |
            Qt.AlignmentFlag.AlignTop
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setBackgroundBrush(QBrush(theme_color('background', TIMELINE_BACKGROUND)))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setViewportMargins(TRACK_HEADER_WIDTH, 0, 0, 0)
        self._track_header = _TrackHeaderWidget(self)
        self._track_header.show()
        self.verticalScrollBar().valueChanged.connect(self._track_header.update)
        self.verticalScrollBar().rangeChanged.connect(
            lambda _min, _max: self._track_header.update()
        )
        self._update_track_header_geometry()
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )

        self._cursor_item = _PlayheadItem()
        self._cursor_item.setRect(0, 0, 2, 1)
        self._cursor_item.setZValue(10)
        self.scene.addItem(self._cursor_item)

        self._ruler = _RulerItem(self)
        self.scene.addItem(self._ruler)

        self.snap_line = QGraphicsLineItem()
        self.snap_line.setPen(QPen(theme_color('accent', SNAP_COLOR), 2))
        self.snap_line.setZValue(9)
        self.snap_line.setVisible(False)
        self.scene.addItem(self.snap_line)

        self.snap_hline = QGraphicsLineItem()
        self.snap_hline.setPen(QPen(theme_color('accent', SNAP_COLOR), 1, Qt.PenStyle.DashLine))
        self.snap_hline.setZValue(9)
        self.snap_hline.setVisible(False)
        self.scene.addItem(self.snap_hline)
        self.apply_theme()

        self.refresh()

    def on_thumbnail_ready(self, key, image):
        """Receive a thumbnail from the worker and refresh the timeline."""
        cache_thumbnail(key, image)
        self.scene.update()

    @property
    def pps(self) -> float:
        return self._pps
    @property
    def zoom(self) -> float:
        return self.pps / PPS_DEFAULT

    def set_zoom(self, target: float):
        target = max(0.25, min(8.0, target))

        old_pps = self.pps
        new_pps = PPS_DEFAULT * target

        if abs(old_pps - new_pps) < 0.01:
            return

        # Conservar el tiempo situado en el centro de la vista
        center = self.viewport().rect().center()
        center_scene = self.mapToScene(center)
        center_time = center_scene.x() / old_pps

        # Conservar la posición temporal del cursor
        cursor_time = self.cursor_x / old_pps

        # Cambiar la escala temporal, no la transformación gráfica
        self.resetTransform()
        self._pps = new_pps

        self.cursor_x = cursor_time * new_pps

        # Actualizar geometría de clips, regla y escena
        self.refresh()

        # Mantener centrada la misma posición temporal
        self.centerOn(
            center_time * new_pps,
            center_scene.y()
        )

        self.viewport().update()

    def zoom_in(self):
        self.set_zoom(self.zoom * 1.25)

    def zoom_out(self):
        self.set_zoom(self.zoom / 1.25)

    def zoom_fit(self):
        total = self.total_duration()

        if total <= 0:
            self.set_zoom(1.0)
            self.horizontalScrollBar().setValue(0)
            return

        available_width = max(100, self.viewport().width() - 30)
        required_time = total + 5.0

        target = available_width / (required_time * PPS_DEFAULT)

        self.set_zoom(target)
        self.horizontalScrollBar().setValue(0)

    def total_duration(self) -> float:
        vid_max = max(
            (c.timeline_start + c.duration for c in self.project.clips),
            default=0.0,
        )
        aud_max = max(
            (a.timeline_start + a.duration for a in self.project.audio_clips),
            default=0.0,
        )
        return max(vid_max, aud_max, text_end(self.project))

    def lane_count(self) -> int:
        return max(1, int(getattr(self.project, "num_audio_tracks", 1)))

    @staticmethod
    def clip_track(clip) -> int:
        track = getattr(clip, "track", 0)
        return 0 if track is None else max(0, int(track))

    def base_video_lane_count(self) -> int:
        max_track = max(
            (self.clip_track(c) for c in self.project.clips),
            default=0,
        )
        return max(1, max_track + 1)

    def video_lane_count(self) -> int:
        count = self.base_video_lane_count()
        if self._drag_preview_track is not None:
            count = max(count, self._drag_preview_track + 1)
        return count

    def video_top(self) -> float:
        return TRACK_Y + text_area_height(self.project)

    def track_y(self, track_index: int) -> float:
        return self.video_top() + max(0, int(track_index)) * VIDEO_LANE_HEIGHT

    def track_for_y(self, y: float) -> int:
        raw = max(0, round((y - self.video_top()) / VIDEO_LANE_HEIGHT))
        return min(raw, self.base_video_lane_count())

    def set_drag_preview_track(self, track: Optional[int]):
        normalized = (
            None
            if track is None
            else max(0, min(int(track), self.base_video_lane_count()))
        )
        if normalized == self._drag_preview_track:
            return
        prev_count = self.video_lane_count()
        self._drag_preview_track = normalized
        if self.video_lane_count() != prev_count:
            self._update_track_layout()
        elif hasattr(self, "_track_header"):
            self._track_header.update()

    def _update_track_layout(self):
        audio_base_y = self.audio_base_y()
        for item in self._items_by_audio_id.values():
            lane = item.track_index if item.track_index is not None else 0
            new_y = audio_base_y + lane * AUDIO_LANE_HEIGHT
            if abs(item.pos().y() - new_y) > 0.5:
                item.setPos(item.pos().x(), new_y)

        scene_w = self.scene.sceneRect().width()
        scene_h = max(
            400.0,
            audio_base_y + self.lane_count() * AUDIO_LANE_HEIGHT + 40.0,
        )
        if abs(self.scene.sceneRect().height() - scene_h) > 0.5:
            self.scene.setSceneRect(0, 0, scene_w, scene_h)

        self.refresh_cursor()
        self.viewport().update()
        if hasattr(self, "_track_header"):
            self._track_header.update()

    def apply_theme(self):
        """Actualiza la apariencia sin modificar el estado de edición."""
        style_path = Path(__file__).with_name("timeline.qss")
        stylesheet = style_path.read_text(encoding="utf-8")
        self.setStyleSheet(theme_qss(stylesheet))

        self.setBackgroundBrush(
            QBrush(theme_color("background", TIMELINE_BACKGROUND))
        )

        if hasattr(self, "snap_line"):
            self.snap_line.setPen(
                QPen(theme_color("accent", SNAP_COLOR), 2)
            )

        if hasattr(self, "snap_hline"):
            self.snap_hline.setPen(
                QPen(
                    theme_color("accent", SNAP_COLOR),
                    1,
                    Qt.PenStyle.DashLine
                )
            )

        if hasattr(self, "_cursor_item"):
            self._cursor_item.update()

        if hasattr(self, "_ruler"):
            self._ruler.update()

        if hasattr(self, "_track_header"):
            self._track_header.update()

        if self.scene is not None:
            self.scene.update()

        self.viewport().update()
    def _update_track_header_geometry(self):
        vp = self.viewport()
        self._track_header.setGeometry(0, vp.y(), TRACK_HEADER_WIDTH, vp.height())

    def audio_base_y(self) -> float:
        last_video_bottom = self.track_y(self.video_lane_count() - 1) + CLIP_H
        return last_video_bottom + VIDEO_AUDIO_GAP

    @recorded("Añadir pista de audio")
    def add_audio_track(self):
        self.project.num_audio_tracks = self.lane_count() + 1
        self.refresh()

    @recorded("Quitar pista de audio")
    def remove_audio_track(self):
        n = self.lane_count()
        if n <= 1:
            return
        last = n - 1
        if any(a.track == last for a in self.project.audio_clips):
            return
        self.project.num_audio_tracks = n - 1
        self.refresh()

    def _preview_at_cursor(self):
        if callable(self.preview_clip_at):
            sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
            self.preview_clip_at(sec)

    def is_magnetic(self, track_index: int = 0) -> bool:
        return self._magnetic_tracks.get(track_index, False)

    @recorded("Pista magnética")
    def toggle_magnetic(self, track_index: int = 0):
        self._magnetic_tracks[track_index] = not self.is_magnetic(track_index)
        if self.is_magnetic(track_index):
            self._magnetize_track(track_index)
        self.refresh()

    def clip_max_source_out(self, clip: Clip) -> Optional[float]:
        src = getattr(clip, "source", "")
        if not src:
            return None
        if src in self._media_duration_cache:
            cached = self._media_duration_cache[src]
            return max(cached, clip.source_out) if cached is not None else None
        if not os.path.isfile(src) or is_image_file(src):
            return None
        try:
            dur, _ = probe_info(src)
            self._media_duration_cache[src] = dur if dur and dur > 0 else None
        except Exception:
            self._media_duration_cache[src] = None
        cached = self._media_duration_cache[src]
        if cached is None:
            return None
        return max(cached, clip.source_out)

    def _magnetize_track(self, track_index: int = 0):
        self.editing.magnetize_track(
            track_index,
            self._dragged_clip_id,
        )

    def has_group_drag(self, clip_id: str) -> bool:
        return (
            self._group_drag is not None
            and len(self._group_drag) > 1
            and clip_id in self._group_drag
        )

    def begin_group_drag(self, lead_item: ClipItem):
        selected = [
            it for it in self.scene.selectedItems()
            if isinstance(it, ClipItem)
        ]
        if len(selected) <= 1 or lead_item not in selected:
            self._group_drag = None
            self._group_drag_lead_id = None
            self._group_drag_ref_dt = 0.0
            self._group_drag_ref_dtrack = 0
            return
        self._sync_dicts_from_scene()
        self._group_drag = {
            it.clip.id: (it.clip.timeline_start, self.clip_track(it.clip))
            for it in selected
        }
        self._group_drag_lead_id = lead_item.clip.id
        self._group_drag_ref_dt = 0.0
        self._group_drag_ref_dtrack = 0

    def _resolve_group_delta(
        self,
        req_dt: float,
        req_dtrack: int,
    ) -> tuple[float, int]:
        if not self._group_drag:
            return req_dt, req_dtrack

        group_ids = set(self._group_drag.keys())
        clips_by_id = {c.id: c for c in self.project.clips}
        min_orig_start = min(s for s, _ in self._group_drag.values())
        min_orig_track = min(tr for _, tr in self._group_drag.values())
        max_orig_track = max(tr for _, tr in self._group_drag.values())
        max_lane = self.base_video_lane_count()

        dtrack = max(-min_orig_track, min(req_dtrack, max_lane - max_orig_track))

        def group_bounds_for_dtrack(cand_dtrack: int) -> Optional[tuple[float, float]]:
            lo_dt = -min_orig_start
            hi_dt = float("inf")
            if cand_dtrack == self._group_drag_ref_dtrack:
                for cid, (orig_s, orig_tr) in self._group_drag.items():
                    clip = clips_by_id.get(cid)
                    if clip is None:
                        continue
                    tr = orig_tr + cand_dtrack
                    ref_s = orig_s + self._group_drag_ref_dt
                    intervals = self.editing.clip_intervals(tr, exclude_ids=group_ids)
                    lo_s, hi_s = same_track_bounds(intervals, ref_s, clip.duration)
                    lo_dt = max(lo_dt, lo_s - orig_s)
                    if hi_s != float("inf"):
                        hi_dt = min(hi_dt, hi_s - orig_s)
                if lo_dt > hi_dt + EPS:
                    return None
                return lo_dt, hi_dt
            return None

        bounds = group_bounds_for_dtrack(dtrack)
        if bounds is not None:
            dt = max(bounds[0], min(bounds[1], req_dt))
            return dt, dtrack

        # Cambio de pista grupal: solo permitir si todo el grupo cabe sin solapar externos
        dt_cand = max(-min_orig_start, req_dt)
        fits = True
        for cid, (orig_s, orig_tr) in self._group_drag.items():
            clip = clips_by_id.get(cid)
            if clip is None:
                continue
            intervals = self.editing.clip_intervals(orig_tr + dtrack, exclude_ids=group_ids)
            if has_overlap(intervals, orig_s + dt_cand, clip.duration):
                fits = False
                break
        if fits:
            return dt_cand, dtrack

        fallback_bounds = group_bounds_for_dtrack(self._group_drag_ref_dtrack)
        if fallback_bounds is not None:
            dt = max(fallback_bounds[0], min(fallback_bounds[1], req_dt))
            return dt, self._group_drag_ref_dtrack
        return self._group_drag_ref_dt, self._group_drag_ref_dtrack

    def _set_group_positions(self, dt: float, dtrack: int):
        if not self._group_drag or self.pps <= 0:
            return
        prev_updating = self._updating_items
        self._updating_items = True
        try:
            for cid, (orig_s, orig_tr) in self._group_drag.items():
                it = self._items_by_clip_id.get(cid)
                if it is None:
                    continue
                target_track = max(0, orig_tr + dtrack)
                it.setPos((orig_s + dt) * self.pps, self.track_y(target_track))
                it._drag_target_track = target_track
        finally:
            self._updating_items = prev_updating
        self._group_drag_ref_dt = dt
        self._group_drag_ref_dtrack = dtrack

    def apply_group_drag(self, lead_item: ClipItem) -> int:
        if not self._group_drag or lead_item.clip.id not in self._group_drag or self.pps <= 0:
            return self.clip_track(lead_item.clip)
        orig_s, orig_tr = self._group_drag[lead_item.clip.id]
        req_dt = (lead_item.pos().x() / self.pps) - orig_s
        req_track = self.track_for_y(lead_item.pos().y())
        req_dtrack = req_track - orig_tr
        dt, dtrack = self._resolve_group_delta(req_dt, req_dtrack)
        self._set_group_positions(dt, dtrack)
        lead_track = max(0, orig_tr + dtrack)
        self.set_drag_preview_track(lead_track)
        return lead_track

    def commit_group_drag(self) -> bool:
        if not self._group_drag or self.pps <= 0:
            return False
        dt, dtrack = self._resolve_group_delta(
            self._group_drag_ref_dt,
            self._group_drag_ref_dtrack,
        )
        clips_by_id = {c.id: c for c in self.project.clips}
        group_ids = set(self._group_drag.keys())
        changed = False
        for cid, (orig_s, orig_tr) in self._group_drag.items():
            clip = clips_by_id.get(cid)
            if clip is None:
                continue
            target_track = max(0, orig_tr + dtrack)
            target_start = max(0.0, orig_s + dt)
            self.editing.move_clip(
                clip,
                target_start,
                target_track=target_track,
                ref_start=None,
                exclude_ids=group_ids,
                sync=False,
            )
            it = self._items_by_clip_id.get(cid)
            if it is not None:
                it._drag_target_track = None
                it._drag_ref_start = None
                it._drag_ref_track = None
            changed = True

        self._group_drag = None
        self._group_drag_lead_id = None
        self._group_drag_ref_dt = 0.0
        self._group_drag_ref_dtrack = 0

        if changed:
            self.editing.sync_transitions()
            tracks = {self.clip_track(c) for c in self.project.clips}
            for tr in tracks:
                if self.is_magnetic(tr):
                    self._magnetize_track(tr)
        return changed

    def begin_ripple(self, clip_item: ClipItem):
        self._sync_dicts_from_scene()
        self._ripple_active = True
        self._ripple_base_x = clip_item.pos().x()
        self._ripple_snapshot = {}
        moved = clip_item.clip
        self._ripple_moved_orig_start = moved.timeline_start
        prev_end, _ = self.editing.trim_bounds(moved)
        self._ripple_min_start = prev_end
        track = self.clip_track(moved)
        for other in self.project.clips:
            if other is moved or self.clip_track(other) != track:
                continue
            if other.timeline_start > moved.timeline_start:
                self._ripple_snapshot[other.id] = other.timeline_start

    def update_ripple(self, clip_item: ClipItem):
        if not self._ripple_active:
            return
        min_delta = self._ripple_min_start - self._ripple_moved_orig_start
        delta_t = max(min_delta, (clip_item.pos().x() - self._ripple_base_x) / self.pps)
        prev_updating = self._updating_items
        self._updating_items = True
        try:
            for clip_id, orig_start in self._ripple_snapshot.items():
                clip = next((c for c in self.project.clips if c.id == clip_id), None)
                if clip is None:
                    continue
                clip.timeline_start = max(0.0, orig_start + delta_t)
                item = self._items_by_clip_id.get(clip_id)
                if item is not None:
                    item.setPos(clip.timeline_start * self.pps, item.pos().y())
                    audio = self._clip_audio_by_id.get(clip_id)
                    if audio is not None:
                        audio.setPos(clip.timeline_start * self.pps, audio.pos().y())
        finally:
            self._updating_items = prev_updating

    def end_ripple(self):
        self._ripple_active = False
        self._ripple_snapshot = {}
        self._ripple_base_x = 0.0
        self._ripple_moved_orig_start = 0.0
        self._ripple_min_start = 0.0

    @recorded("Dividir clip")
    def split_clip(self, clip: Clip, sec: float):
        return self.editing.split_clip(clip, sec)
    @recorded("Dividir audio")
    def split_audio(self, audio: AudioClip, sec: float):
        return self.editing.split_audio(audio, sec)
    @recorded("Dividir")
    def split_at_cursor(self) -> bool:
        sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
        selected = self.scene.selectedItems()
        did_split = False
        new_clip_pairs = []
        new_audio_pairs = []

        if selected:
            audio_by_id = {a.id: a for a in self.project.audio_clips}
            clip_by_id = {c.id: c for c in self.project.clips}
            for item in selected:
                if isinstance(item, ClipItem):
                    right = self.split_clip(item.clip, sec)
                    if right is not None:
                        did_split = True
                        new_clip_pairs.append((item.clip.id, right.id))
                elif isinstance(item, AudioBlockItem):
                    if item.audio_clip_id in audio_by_id:
                        ac = audio_by_id[item.audio_clip_id]
                        right = self.split_audio(ac, sec)
                        if right is not None:
                            did_split = True
                            new_audio_pairs.append((ac.id, right.id))
                    elif item.clip_id in clip_by_id:
                        c = clip_by_id[item.clip_id]
                        right = self.split_clip(c, sec)
                        if right is not None:
                            did_split = True
                            new_clip_pairs.append((c.id, right.id))
        else:
            for c in list(self.project.clips):
                if self.split_clip(c, sec) is not None:
                    did_split = True
            for ac in list(self.project.audio_clips):
                if self.split_audio(ac, sec) is not None:
                    did_split = True

        did_split = split_text(self, sec, selected) or did_split

        if did_split:
            self.refresh()
            for left_id, right_id in new_clip_pairs:
                left_item = self._items_by_clip_id.get(left_id)
                right_item = self._items_by_clip_id.get(right_id)
                if left_item is not None:
                    left_item.setSelected(False)
                if right_item is not None:
                    right_item.setSelected(True)
            for left_id, right_id in new_audio_pairs:
                left_item = self._items_by_audio_id.get(left_id)
                right_item = self._items_by_audio_id.get(right_id)
                if left_item is not None:
                    left_item.setSelected(False)
                if right_item is not None:
                    right_item.setSelected(True)
            self._preview_at_cursor()
        return did_split

    @recorded("Cambiar transición")
    def change_transition_type(self, transition, trans_type: str):
        if not self.editing.set_transition_type(transition, trans_type):
            return False
        self.refresh()
        self._preview_at_cursor()
        return True

    @recorded("Eliminar")
    def delete_selected(self):
        selected = self.scene.selectedItems()
        if not selected:
            return

        clip_ids = {
            item.clip.id for item in selected
            if isinstance(item, ClipItem)
        }
        audio_ids = {
            item.audio_clip_id for item in selected
            if isinstance(item, AudioBlockItem) and item.audio_clip_id
        }
        detach_ids = {
            item.clip_id for item in selected
            if isinstance(item, AudioBlockItem) and item.clip_id
        }

        transition_ids = {
            item.transition.id for item in selected
            if isinstance(item, TransitionItem)
        }
        remove_selected_text(self, selected)
        self.editing.delete_selected(clip_ids, audio_ids, detach_ids, transition_ids=transition_ids)
        self.refresh()
        self._preview_at_cursor()
    def _sync_dicts_from_scene(self):
        self._items_by_clip_id = {}
        self._items_by_audio_id = {}
        self._clip_audio_by_id = {}
        self._items_by_transition_id = {}
        for item in self.scene.items():
            if isinstance(item, ClipItem):
                self._items_by_clip_id[item.clip.id] = item
            elif isinstance(item, AudioBlockItem):
                if item.audio_clip_id:
                    self._items_by_audio_id[item.audio_clip_id] = item
                elif item.clip_id:
                    self._clip_audio_by_id[item.clip_id] = item
            elif isinstance(item, TransitionItem):
                self._items_by_transition_id[item.transition.id] = item


    def refresh(self):
        if not self._ripple_active:
            tracks = {
                self.clip_track(c)
                for c in self.project.clips
            } | {0}

            for t in tracks:
                if self.is_magnetic(t):
                    self._magnetize_track(t)

            self._dragged_clip_id = None
            self._drag_preview_track = None

        self._sync_dicts_from_scene()

        current_video_ids = {c.id for c in self.project.clips}
        if not self._ripple_active:
            self.editing.sync_transitions()
        current_audio_ids = {a.id for a in self.project.audio_clips}
        current_transition_ids = {tr.id for tr in getattr(self.project, "transitions", [])}

        # Remove obsolete graphics items
        for item in list(self.scene.items()):
            if isinstance(item, ClipItem):
                if item.clip.id not in current_video_ids:
                    self.scene.removeItem(item)
                    self._items_by_clip_id.pop(item.clip.id, None)

            elif isinstance(item, AudioBlockItem):
                if item.audio_clip_id and item.audio_clip_id not in current_audio_ids:
                    self.scene.removeItem(item)
                    self._items_by_audio_id.pop(item.audio_clip_id, None)

                elif item.clip_id and item.clip_id not in current_video_ids:
                    self.scene.removeItem(item)
                    self._clip_audio_by_id.pop(item.clip_id, None)

            elif isinstance(item, TransitionItem):
                if item.transition.id not in current_transition_ids:
                    self.scene.removeItem(item)
                    self._items_by_transition_id.pop(item.transition.id, None)

        prev_updating = self._updating_items
        self._updating_items = True
        try:
            # Video clips and their embedded audio
            for clip in self.project.clips:
                ty = self.track_y(self.clip_track(clip))
                item = self._items_by_clip_id.get(clip.id)

                if item is None:
                    item = ClipItem(clip, self, self.pps)
                    self.scene.addItem(item)
                    self._items_by_clip_id[clip.id] = item

                else:
                    item.pps = self.pps
                    tx = clip.timeline_start * self.pps
                    tw = max(36.0, clip.duration * self.pps)

                    if item.pos().x() != tx or item.pos().y() != ty:
                        item.setPos(tx, ty)

                    if abs(item.rect().width() - tw) > 0.5:
                        item.setRect(0, 0, tw, CLIP_H)
                item.audio_item = None
                item.volume = clip.volume
                item.update()
        finally:
            self._updating_items = prev_updating
        # Independent audio clips
        audio_base_y = self.audio_base_y()
        for ac in self.project.audio_clips:
            lane = ac.track if ac.track is not None else 0
            y = audio_base_y + lane * AUDIO_LANE_HEIGHT

            item = self._items_by_audio_id.get(ac.id)
            label = ac.source.split("/")[-1].split("\\")[-1][:8]

            if item is None:
                item = AudioBlockItem(
                    ac.timeline_start,
                    ac.duration,
                    self.pps,
                    label=label,
                    clip_id=None,
                    audio_clip_id=ac.id,
                    y=y,
                    track_index=lane,
                    source=ac.source,
                    source_in=ac.source_in,
                    source_out=ac.source_out,
                    audio_clip=ac,
                )

                self.scene.addItem(item)
                self._items_by_audio_id[ac.id] = item

            else:
                item.pps = self.pps
                tx = ac.timeline_start * self.pps
                tw = max(4.0, ac.duration * self.pps)

                if item.pos().x() != tx or item.pos().y() != y:
                    prev_audio_updating = self._updating_items
                    self._updating_items = True
                    try:
                        item.setPos(tx, y)
                    finally:
                        self._updating_items = prev_audio_updating

                if abs(item.rect().width() - tw) > 0.01:
                    item.setRect(0, 0, tw, AUDIO_H)

                if item.track_index != lane:
                    item.track_index = lane

                if (
                    item.source_in != ac.source_in
                    or item.source_out != ac.source_out
                ):
                    item.update_source_range(
                        ac.source_in,
                        ac.source_out
                    )

                # Keep the graphics item connected to the current model
                item.audio_clip = ac
                item.volume = ac.volume
                item.update()

        # Transiciones independientes
        for tr in getattr(self.project, "transitions", []):
            item = self._items_by_transition_id.get(tr.id)
            if item is None:
                item = TransitionItem(tr, self, self.pps)
                self.scene.addItem(item)
                self._items_by_transition_id[tr.id] = item
            else:
                item.transition = tr
                item.update_geometry()

        refresh_text_items(self)

        # Scene dimensions
        total = self.total_duration()

        scene_w = max(
            800.0,
            (total + 5.0) * self.pps
        )

        scene_h = max(
            400.0,
            audio_base_y + self.lane_count() * AUDIO_LANE_HEIGHT + 40.0
        )

        self.scene.setSceneRect(
            0,
            0,
            scene_w,
            scene_h
        )

        self._ruler.setRect(
            0,
            0,
            scene_w,
            RULER_H
        )

        self._ruler.setPos(0, 0)

        self.refresh_cursor()
        self.viewport().update()
        if hasattr(self, "_track_header"):
            self._track_header.update()

    # -------------------------------------------------------------- historial

    def set_project(self, project):
        """Cambia de proyecto y descarta el historial del anterior."""
        self.history.clear()
        self.project = project
        self.editing.project = project
        self.refresh()

    def _capture_state(self) -> State:
        selected = set()
        for item in self.scene.selectedItems():
            if isinstance(item, ClipItem):
                selected.add(item.clip.id)
            elif isinstance(item, AudioBlockItem):
                selected.add(item.audio_clip_id or item.clip_id)
            elif isinstance(item, TransitionItem):
                selected.add(item.transition.id)
            elif isinstance(item, TextTimelineItem):
                selected.add(item.clip.id)
        return State(
            model=snapshot_model(self.project),
            view={"magnetic": {t: True for t, on in self._magnetic_tracks.items() if on}},
            selection=frozenset(selected),
        )

    def _apply_state(self, state: State):
        self.end_ripple()
        self._group_drag = None
        self._group_drag_lead_id = None
        self._dragged_clip_id = None
        self._drag_preview_track = None
        restore_model(self.project, state.model)
        self._magnetic_tracks = dict(state.view["magnetic"])
        self.scene.clearSelection()
        self.refresh()
        for items in (self._items_by_clip_id, self._items_by_audio_id, self._items_by_transition_id,
                      getattr(self, "_items_by_text_id", {})):
            for item_id, item in items.items():
                item.setSelected(item_id in state.selection)
        if callable(self.on_history_applied):
            self.on_history_applied()
        else:
            self._preview_at_cursor()

    def refresh_cursor(self):
        scene_h = self.scene.sceneRect().height()
        self._cursor_item.setRect(0, 0, 2, max(1.0, scene_h - RULER_H))
        self._cursor_item.setPos(self.cursor_x, RULER_H)

        sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
        total = self.total_duration()
        if callable(self.on_cursor_moved):
            self.on_cursor_moved(sec, total)

    def _snap_threshold_scene(self) -> float:
        return 8.0
    def _snap_candidates_x(
        self,
        exclude_items=(),
        track_index: Optional[int] = None,
    ) -> list[float]:
        excluded = set(exclude_items)
        xs: list[float] = [0.0]

        if self.cursor_x > 0:
            xs.append(self.cursor_x)

        for item in self.scene.items():
            if item in excluded or not isinstance(
                item, (ClipItem, AudioBlockItem, TextTimelineItem)
            ):
                continue

            x = item.pos().x()
            w = item.rect().width()

            xs.append(x)
            xs.append(x + w)

            if isinstance(item, ClipItem):
                xs.append(x + w / 2.0)
        return xs
    def snap_clip(
        self,
        clip_item: ClipItem,
        threshold_px: Optional[float] = None,
        track_index: Optional[int] = None,
    ):
        self._dragged_clip_id = clip_item.clip.id
        target_track = (
            self.clip_track(clip_item.clip)
            if track_index is None
            else max(0, int(track_index))
        )
        threshold = (self._snap_threshold_scene()
                     if threshold_px is None else threshold_px)

        is_group = not self._ripple_active and self.has_group_drag(clip_item.clip.id)
        selected_items = [
            it for it in self.scene.selectedItems()
            if isinstance(it, ClipItem)
        ]
        selected_ids = (
            set(self._group_drag.keys())
            if is_group and self._group_drag is not None
            else {clip_item.clip.id}
        )
        exclude = [clip_item] + [it for it in selected_items if it is not clip_item]
        if getattr(clip_item, "audio_item", None) is not None:
            exclude.append(clip_item.audio_item)
        candidates = self._snap_candidates_x(exclude)

        best_delta = threshold
        snap_x: Optional[float] = None
        new_x: Optional[float] = None

        left = clip_item.pos().x()
        w = max(0.0, clip_item.clip.duration * self.pps) if self.pps > 0 else clip_item.rect().width()
        right = left + w
        center = left + w / 2.0

        if self._ripple_active:
            ripple_ex = set(self._ripple_snapshot.keys()) | {clip_item.clip.id}
            intervals = self.editing.clip_intervals(target_track, exclude_ids=ripple_ex)
        else:
            intervals = self.editing.clip_intervals(target_track, exclude_ids=selected_ids)

        for cx in candidates:
            for edge, offset in ((left, 0.0), (right, w), (center, w / 2.0)):
                d = abs(edge - cx)
                cand_x = cx - offset
                if cand_x < -1e-6:
                    continue
                if self.pps > 0:
                    cand_start = max(0.0, cand_x) / self.pps
                    if is_group and self._group_drag is not None:
                        orig_s, _ = self._group_drag[clip_item.clip.id]
                        cand_dt = cand_start - orig_s
                        res_dt, res_dtrack = self._resolve_group_delta(
                            cand_dt, self._group_drag_ref_dtrack
                        )
                        if res_dtrack != self._group_drag_ref_dtrack or abs(res_dt - cand_dt) > EPS:
                            continue
                    elif has_overlap(intervals, cand_start, clip_item.clip.duration):
                        continue
                if d < best_delta:
                    best_delta = d
                    snap_x = cx
                    new_x = cand_x

        if new_x is not None and new_x >= -1e-6:
            if is_group and self._group_drag is not None and self.pps > 0:
                orig_s, _ = self._group_drag[clip_item.clip.id]
                cand_dt = max(0.0, new_x) / self.pps - orig_s
                self._set_group_positions(cand_dt, self._group_drag_ref_dtrack)
            else:
                clip_item.setPos(max(0.0, new_x), clip_item.pos().y())

        if snap_x is not None:
            self.snap_line.setLine(snap_x, RULER_H, snap_x,
                                   self.scene.sceneRect().height())
            self.snap_line.setVisible(True)
        else:
            self.snap_line.setVisible(False)
        self._ruler.update()

    def snap_audio(self, audio_item: AudioBlockItem, event=None,
                   threshold_px: Optional[float] = None):
        threshold = (self._snap_threshold_scene()
                     if threshold_px is None else threshold_px)

        exclude = [audio_item]
        if audio_item.clip_id and audio_item.clip_id in self._items_by_clip_id:
            exclude.append(self._items_by_clip_id[audio_item.clip_id])
        candidates = self._snap_candidates_x(exclude)

        best_delta = threshold
        snap_x: Optional[float] = None
        new_x: Optional[float] = None

        left = audio_item.pos().x()
        w = audio_item.rect().width()
        right = left + w
        lane = max(0, round((audio_item.pos().y() - self.audio_base_y()) / AUDIO_LANE_HEIGHT))
        ac = audio_item.audio_clip
        ref_start = None
        if ac is not None:
            cur_track = ac.track if ac.track is not None else 0
            ref_track = (
                audio_item._drag_ref_track
                if audio_item._drag_ref_track is not None
                else cur_track
            )
            if lane == ref_track:
                ref_start = (
                    audio_item._drag_ref_start
                    if audio_item._drag_ref_start is not None
                    else ac.timeline_start
                )

        for cx in candidates:
            for edge, offset in ((left, 0.0), (right, w)):
                d = abs(edge - cx)
                if d < best_delta:
                    cand_x = cx - offset
                    if cand_x < -1e-6:
                        continue
                    if ac is not None and self.pps > 0:
                        cand_start = max(0.0, cand_x) / self.pps
                        if not self.editing.can_place_audio(
                            ac,
                            lane,
                            cand_start,
                            ref_start=ref_start,
                            tol=0.5 / self.pps,
                        ):
                            continue
                    best_delta = d
                    snap_x = cx
                    new_x = cand_x

        if new_x is not None and new_x >= -1e-6:
            target_x = max(0.0, new_x)
            audio_item.setPos(target_x, audio_item.pos().y())
            if abs(audio_item.pos().x() - target_x) > 0.5:
                snap_x = None

        if snap_x is not None:
            self.snap_line.setLine(snap_x, RULER_H, snap_x,
                                   self.scene.sceneRect().height())
            self.snap_line.setVisible(True)
        else:
            self.snap_line.setVisible(False)
        self._ruler.update()
        self.snap_hline.setVisible(False)


    def _find_free_audio_lane(self, start: float, end: float) -> int:
        return self.editing.find_free_audio_lane(start, end)
    @recorded("Separar audio")
    def separate_audio(self, clip: Clip):
        audio = self.editing.separate_audio(clip)
        if audio is not None:
            self.refresh()
        return audio
    # ?? Importar medios mediante drag and drop ???????????????
    def _find_drop_cut(self, mime, scene_pos):
        if self.pps <= 0:
            return None
        try:
            payload = json.loads(bytes(mime.data(TRANSITION_MIME)).decode("utf-8"))
        except Exception:
            return None
        media_type = payload.get("media_type", "video")
        trans_type = payload.get("type", "crossfade" if media_type == "audio" else "cross_dissolve")
        duration = float(payload.get("duration", 1.0) or 1.0)
        time_sec = max(0.0, scene_pos.x() / self.pps)
        max_dist = max(0.75, 48.0 / self.pps)
        audio_top = self.audio_base_y()

        if media_type == "video":
            if not (self.video_top() - 12 <= scene_pos.y() <= audio_top):
                return None
            track = min(
                self.video_lane_count() - 1,
                max(0, int((scene_pos.y() - self.video_top()) // VIDEO_LANE_HEIGHT)),
            )
            y = self.track_y(track)
            h = CLIP_H
        else:
            if scene_pos.y() < audio_top - 10:
                return None
            track = max(0, int((scene_pos.y() - audio_top) // AUDIO_LANE_HEIGHT))
            y = audio_top + track * AUDIO_LANE_HEIGHT
            h = AUDIO_H

        pair = self.editing.find_cut_pair(media_type, track, time_sec, max_distance=max_dist)
        if pair is None:
            return None
        left, right, cut = pair
        return {
            "media_type": media_type,
            "trans_type": trans_type,
            "duration": duration,
            "from_clip": left,
            "to_clip": right,
            "cut": cut,
            "y": y,
            "h": h,
        }

    def _set_drop_cut_preview(self, info):
        if info is None:
            if self._drop_cut_preview is not None:
                self._drop_cut_preview.setVisible(False)
            return
        if self._drop_cut_preview is None:
            self._drop_cut_preview = QGraphicsRectItem()
            self._drop_cut_preview.setZValue(8)
            self._drop_cut_preview.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.scene.addItem(self._drop_cut_preview)
        color = theme_color("accent", DROP_PREVIEW_AUDIO) if info["media_type"] == "audio" else theme_color("accent_hover", DROP_PREVIEW_VIDEO)
        fill = QColor(color)
        fill.setAlpha(95)
        self._drop_cut_preview.setPen(QPen(color, 2.0, Qt.PenStyle.DashLine))
        self._drop_cut_preview.setBrush(QBrush(fill))
        w = max(10.0, info["duration"] * self.pps)
        x = info["cut"] * self.pps - w * 0.5
        self._drop_cut_preview.setRect(0, 0, w, info["h"])
        self._drop_cut_preview.setPos(x, info["y"])
        self._drop_cut_preview.setVisible(True)

    def dragLeaveEvent(self, event):
        self._set_drop_cut_preview(None)
        super().dragLeaveEvent(event)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(TRANSITION_MIME):
            event.acceptProposedAction()
            return
        if mime.hasText() and mime.text().strip():
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(TRANSITION_MIME):
            pos = self.mapToScene(event.position().toPoint())
            info = self._find_drop_cut(mime, pos)
            self._set_drop_cut_preview(info)
            if info is not None:
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.ignore()
            return
        self._set_drop_cut_preview(None)
        if mime.hasText() and mime.text().strip():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    @recorded("Añadir transición")
    def _drop_transition_info(self, info):
        tr = self.editing.add_transition(
            info["media_type"],
            info["from_clip"].id,
            info["to_clip"].id,
            trans_type=info["trans_type"],
            duration=info["duration"],
        )
        if tr is None:
            return False
        self.scene.clearSelection()
        self.refresh()
        item = self._items_by_transition_id.get(tr.id)
        if item is not None:
            item.setSelected(True)
        self._preview_at_cursor()
        return True

    @recorded("Añadir clip")
    def dropEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(TRANSITION_MIME):
            pos = self.mapToScene(event.position().toPoint())
            info = self._find_drop_cut(mime, pos)
            self._set_drop_cut_preview(None)
            if info is not None and self._drop_transition_info(info):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.ignore()
            return

        path = mime.text().strip()
        if not path or not os.path.isfile(path):
            event.ignore()
            return

        pos = self.mapToScene(event.position().toPoint())

        video_lane_top = self.video_top() - 12
        audio_base = self.audio_base_y()

        if pos.y() < video_lane_top:
            event.ignore()
            return

        if self.pps <= 0:
            event.ignore()
            return

        try:
            duration, _ = probe_info(path)
        except Exception as exc:
            print(f"No se pudo importar el medio: {exc}")
            event.ignore()
            return

        start = max(0.0, pos.x() / self.pps)
        ext = os.path.splitext(path)[1].lower()

        audio_extensions = {
            ".mp3", ".wav", ".aac", ".m4a",
            ".flac", ".ogg",
        }

        if ext in audio_extensions:
            lane = self.editing.find_free_audio_lane(
                start, start + duration
            )

            audio = AudioClip(
                id=str(uuid.uuid4()),
                source_clip_id="",
                source=os.path.abspath(path),
                timeline_start=start,
                source_in=0.0,
                source_out=duration,
                track=lane,
            )

            self.project.audio_clips.append(audio)
            self.project.num_audio_tracks = max(
                self.project.num_audio_tracks, lane + 1
            )

        else:
            video_lane_bottom = audio_base

            if pos.y() > video_lane_bottom:
                event.ignore()
                return

            track = min(
                self.video_lane_count() - 1,
                max(
                    0,
                    int(
                        (pos.y() - self.video_top())
                        // VIDEO_LANE_HEIGHT
                    ),
                ),
            )

            clip = Clip(
                id=str(uuid.uuid4()),
                source=os.path.abspath(path),
                timeline_start=start,
                source_in=0.0,
                source_out=duration,
                track=track,
            )

            if not self.editing.insert_clip(
                clip, track_index=track, allow_shift=True
            ):
                event.ignore()
                return


        placed_start = start
        if ext not in audio_extensions:
            placed_start = clip.timeline_start
        self.refresh()
        self.cursor_x = placed_start * self.pps
        self.refresh_cursor()
        if callable(self.preview_clip_at):
            self.preview_clip_at(placed_start)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def mousePressEvent(self, event):
        # Todo lo que se arrastre hasta soltar el botón es una sola operación.
        if event.button() == Qt.MouseButton.LeftButton:
            self.history.begin_interaction()
        self._handle_mouse_press(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.history.begin_interaction()
        super().mouseDoubleClickEvent(event)

    def _handle_mouse_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            item = self.itemAt(event.position().toPoint())

            cursor_hit = (
                pos.y() >= RULER_H
                and abs(pos.x() - self.cursor_x) <= 8
            )

            if pos.y() < RULER_H or cursor_hit:
                self._scrubbing = True
                self.cursor_x = max(0.0, pos.x())
                self.refresh_cursor()
                self._preview_at_cursor()
                event.accept()
                return

            if isinstance(item, (ClipItem, TextTimelineItem)):
                self.cursor_x = max(0.0, pos.x())
                self.refresh_cursor()
                self._preview_at_cursor()
                super().mousePressEvent(event)
                return

            if item is None or item in (self.snap_line, self.snap_hline):
                self.cursor_x = max(0.0, pos.x())
                self.refresh_cursor()
                self._preview_at_cursor()

        super().mousePressEvent(event)
    def mouseMoveEvent(self, event):
        if self._scrubbing:
            pos = self.mapToScene(event.position().toPoint())
            self.cursor_x = max(0.0, pos.x())
            self.refresh_cursor()
            self._preview_at_cursor()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def _commit_audio_drag(self) -> bool:
        if self.pps <= 0:
            return False
        audio_by_id = {a.id: a for a in self.project.audio_clips}
        base_y = self.audio_base_y()
        changed = False
        for item in self.scene.selectedItems():
            if not isinstance(item, AudioBlockItem):
                continue
            audio = audio_by_id.get(item.audio_clip_id)
            if audio is None:
                continue
            x = item.pos().x()
            lane = max(0, round((item.pos().y() - base_y) / AUDIO_LANE_HEIGHT))
            if getattr(item, "_trim_mode", None) is not None or getattr(item, "_dragging_volume", False):
                continue
            if (abs(x - audio.timeline_start * self.pps) <= 0.5
                    and lane == (audio.track or 0)):
                item._drag_ref_start = None
                item._drag_ref_track = None
                continue
            self.editing.move_clip(
                audio,
                max(0.0, x / self.pps),
                target_track=lane,
                ref_start=item._drag_ref_start,
                sync=False,   # sincronizar al final: varios clips pueden moverse juntos
            )
            item._drag_ref_start = None
            item._drag_ref_track = None
            self.project.num_audio_tracks = max(self.lane_count(), lane + 1)
            changed = True
        if changed:
            self.editing.sync_transitions()
        return changed

    def mouseReleaseEvent(self, event):
        self._handle_mouse_release(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.history.end_interaction()

    def _handle_mouse_release(self, event):
        if self._scrubbing and event.button() == Qt.MouseButton.LeftButton:
            self._scrubbing = False
            event.accept()
            return

        # Antes de super(): las posiciones aún corresponden al diseño actual.
        group_moved = (
            event.button() == Qt.MouseButton.LeftButton
            and not self._ripple_active
            and self._group_drag is not None
            and self.commit_group_drag()
        )
        audio_moved = (
            event.button() == Qt.MouseButton.LeftButton
            and self._commit_audio_drag()
        )

        super().mouseReleaseEvent(event)

        self.snap_line.setVisible(False)
        self.snap_hline.setVisible(False)
        self._ruler.update()
        was_ripple = self._ripple_active
        self.end_ripple()
        self._group_drag = None
        self._group_drag_lead_id = None

        if self._dragged_clip_id is not None:
            item = self._items_by_clip_id.get(self._dragged_clip_id)
            if item is not None and not group_moved:
                target_start = (
                    max(0.0, item.pos().x() / self.pps)
                    if self.pps > 0
                    else item.clip.timeline_start
                )
                if not was_ripple:
                    target_track = (
                        item._drag_target_track
                        if item._drag_target_track is not None
                        else self.track_for_y(item.pos().y())
                    )
                    self.editing.move_clip(
                        item.clip,
                        target_start,
                        target_track=target_track,
                        ref_start=item._drag_ref_start,
                    )
                    item._drag_target_track = None
                else:
                    exclude = set(self._ripple_snapshot.keys())
                    self.editing.move_clip(
                        item.clip,
                        target_start,
                        target_track=self.clip_track(item.clip),
                        ref_start=item._drag_ref_start,
                        exclude_ids=exclude,
                    )
            self.set_drag_preview_track(None)
            self.refresh()
        else:
            self.set_drag_preview_track(None)
            if group_moved or audio_moved or was_ripple:
                self.refresh()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Delete) or event.key() in (
            Qt.Key.Key_Delete, Qt.Key.Key_Backspace
        ):
            if self.scene.selectedItems():
                self.delete_selected()
                event.accept()
                return

        if event.key() == Qt.Key.Key_S and not (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.split_at_cursor()
            event.accept()
            return

        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and event.key() in (
            Qt.Key.Key_B, Qt.Key.Key_K
        ):
            self.split_at_cursor()
            event.accept()
            return

        if event.key() == Qt.Key.Key_M and not event.modifiers():
            selected_clips = [
                it for it in self.scene.selectedItems()
                if isinstance(it, ClipItem)
            ]
            target_track = (
                self.clip_track(selected_clips[0].clip)
                if selected_clips else 0
            )
            self.toggle_magnetic(target_track)
            event.accept()
            return

        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        super().contextMenuEvent(event)
        if event.isAccepted():
            return

        pos = self.mapToScene(event.pos())
        item = self.itemAt(event.pos())
        if item is None or item in (
            self._cursor_item, self._ruler, self.snap_line, self.snap_hline
        ):
            self.cursor_x = max(0.0, pos.x())
            self.refresh_cursor()
            self._preview_at_cursor()

        menu = QMenu(self)
        self.history.add_menu_actions(menu)
        menu.addSeparator()
        menu.addAction("Split at Playhead (S)").triggered.connect(self.split_at_cursor)

        if isinstance(item, ClipItem) and not item.clip.audio_detached:
            menu.addAction("Separate Audio from Video").triggered.connect(
                lambda _checked=False, c=item.clip: self.separate_audio(c)
            )

        if self.scene.selectedItems() or isinstance(item, (ClipItem, AudioBlockItem)):
            if isinstance(item, (ClipItem, AudioBlockItem)) and not item.isSelected():
                self.scene.clearSelection()
                item.setSelected(True)
            menu.addAction("Delete (Del)").triggered.connect(self.delete_selected)

        if isinstance(item, ClipItem):
            target_track = self.clip_track(item.clip)
        elif self.track_y(0) <= pos.y() < self.audio_base_y():
            target_track = min(
                self.video_lane_count() - 1,
                max(0, int((pos.y() - self.video_top()) // VIDEO_LANE_HEIGHT)),
            )
        else:
            target_track = 0

        menu.addSeparator()
        mag_on = self.is_magnetic(target_track)
        act_mag = menu.addAction(
            f"Magnetic Track {target_track + 1} ({'ON' if mag_on else 'OFF'})"
        )
        act_mag.triggered.connect(
            lambda _checked=False, t=target_track: self.toggle_magnetic(t)
        )

        menu.exec(event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()

            if delta == 0:
                super().wheelEvent(event)
                return

            factor = 1.15 if delta > 0 else 1.0 / 1.15

            self.set_zoom(self.zoom * factor)

            event.accept()
            return
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta = event.angleDelta().y()
            hbar = self.horizontalScrollBar()
            hbar.setValue(hbar.value() - delta // 2)
            event.accept()
            return
        super().wheelEvent(event)

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        scene_w = self.scene.sceneRect().width()
        x0 = max(0.0, rect.left())
        x1 = min(scene_w, rect.right())
        if x1 <= x0:
            return
        w = x1 - x0

        for i in range(self.video_lane_count()):
            sy = self.track_y(i)
            if sy + CLIP_H < rect.top() or sy > rect.bottom():
                continue
            painter.fillRect(QRectF(x0, sy, w, CLIP_H), theme_color('background', VIDEO_SCENE_BACKGROUND))
            painter.setPen(QPen(theme_color('border_subtle', VIDEO_SCENE_BORDER), 1))
            painter.drawLine(QPointF(x0, sy + CLIP_H), QPointF(x1, sy + CLIP_H))

        audio_base = self.audio_base_y()
        for j_idx in range(self.lane_count()):
            sy = audio_base + j_idx * AUDIO_LANE_HEIGHT
            if sy + AUDIO_H < rect.top() or sy > rect.bottom():
                continue
            painter.fillRect(QRectF(x0, sy, w, AUDIO_H), theme_color('background', AUDIO_SCENE_BACKGROUND))
            painter.setPen(QPen(theme_color('border_subtle', AUDIO_SCENE_BORDER), 1))
            painter.drawLine(QPointF(x0, sy + AUDIO_H), QPointF(x1, sy + AUDIO_H))

    def scrollContentsBy(self, dx: int, dy: int):
        super().scrollContentsBy(dx, dy)
        if dy != 0 and hasattr(self, "_track_header"):
            self._track_header.update()

    def viewportEvent(self, event):
        res = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize and hasattr(self, "_track_header"):
            self._update_track_header_geometry()
        return res

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_track_header"):
            self._update_track_header_geometry()
        self.refresh_cursor()




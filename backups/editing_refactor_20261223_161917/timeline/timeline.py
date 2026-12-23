# timeline.py
from __future__ import annotations

import copy
import uuid
from typing import Optional

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPolygonF, QKeySequence
)
from PySide6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsLineItem,
    QGraphicsRectItem, QMenu
)

from project.clips import (
    Clip, AudioClip, ClipItem, AudioBlockItem,
    TRACK_Y, CLIP_H, AUDIO_Y, AUDIO_H,
    AUDIO_LANE_HEIGHT, AUDIO_LANE_GAP,
)

PPS_DEFAULT = 50
RULER_H = 24


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


class _RulerItem(QGraphicsRectItem):
    def __init__(self, timeline_view: "TimelineView"):
        super().__init__(0, 0, 1, RULER_H)
        self.timeline_view = timeline_view
        self.setBrush(QBrush(QColor("#171426")))
        self.setPen(QPen(QColor("#2a2540"), 1))
        self.setZValue(5)

    def paint(self, painter, option, widget=None):
        r = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(r, QColor("#171426"))

        painter.setPen(QPen(QColor("#2a2540"), 1))
        painter.drawLine(QPointF(r.left(), r.bottom()),
                         QPointF(r.right(), r.bottom()))

        pps = self.timeline_view.pps
        effective_pps = pps * self.timeline_view.zoom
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
                painter.setPen(QPen(QColor("#3a3560"), 1))
                painter.drawLine(QPointF(x, r.bottom() - 4),
                                 QPointF(x, r.bottom()))
            t += minor

        t = max(0.0, (int(left / (pps * major))) * major)
        while t * pps <= right:
            x = t * pps
            if x >= left:
                painter.setPen(QPen(QColor("#6d688a"), 1))
                painter.drawLine(QPointF(x, 0), QPointF(x, r.bottom()))
                painter.setPen(QPen(QColor("#b9b4d0")))
                painter.drawText(QRectF(x + 3, 2, 60, RULER_H - 4),
                                 Qt.AlignmentFlag.AlignLeft |
                                 Qt.AlignmentFlag.AlignVCenter,
                                 fmt_time(t))
            t += major

        if self.timeline_view.snap_line.isVisible():
            sx = self.timeline_view.snap_line.line().x1()
            painter.setBrush(QBrush(QColor("#ff6b9d")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(QPolygonF([
                QPointF(sx, RULER_H),
                QPointF(sx - 5, RULER_H + 8),
                QPointF(sx + 5, RULER_H + 8),
            ]))


class TimelineView(QGraphicsView):
    def __init__(self, project, preview, on_cursor_moved, preview_clip_at):
        super().__init__()

        self.project = project
        self.preview = preview
        self.on_cursor_moved = on_cursor_moved
        self.preview_clip_at = preview_clip_at

        self._pps = float(PPS_DEFAULT)
        self.cursor_x = 0.0
        self._scrubbing = False
        self._dragged_clip_id: Optional[str] = None

        self._magnetic_tracks: dict[int, bool] = {}

        self._items_by_clip_id: dict[str, ClipItem] = {}
        self._items_by_audio_id: dict[str, AudioBlockItem] = {}
        self._clip_audio_by_id: dict[str, AudioBlockItem] = {}

        self._ripple_active = False
        self._ripple_snapshot: dict[str, float] = {}
        self._ripple_base_x = 0.0

        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setBackgroundBrush(QBrush(QColor("#121020")))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )

        self._cursor_item = QGraphicsRectItem(0, 0, 2, 1)
        self._cursor_item.setBrush(QBrush(QColor("#ffffff")))
        self._cursor_item.setPen(QPen(QColor("#9b6bff"), 1))
        self._cursor_item.setZValue(10)
        self.scene.addItem(self._cursor_item)

        self._ruler = _RulerItem(self)
        self.scene.addItem(self._ruler)

        self.snap_line = QGraphicsLineItem()
        self.snap_line.setPen(QPen(QColor("#ff6b9d"), 2))
        self.snap_line.setZValue(9)
        self.snap_line.setVisible(False)
        self.scene.addItem(self.snap_line)

        self.snap_hline = QGraphicsLineItem()
        self.snap_hline.setPen(QPen(QColor("#ff6b9d"), 1, Qt.PenStyle.DashLine))
        self.snap_hline.setZValue(9)
        self.snap_hline.setVisible(False)
        self.scene.addItem(self.snap_hline)

        self.refresh()

    @property
    def pps(self) -> float:
        return self._pps

    @property
    def zoom(self) -> float:
        return self.transform().m11()

    def total_duration(self) -> float:
        vid_max = max(
            (c.timeline_start + c.duration for c in self.project.clips),
            default=0.0,
        )
        aud_max = max(
            (a.timeline_start + a.duration for a in self.project.audio_clips),
            default=0.0,
        )
        return max(vid_max, aud_max)

    def lane_count(self) -> int:
        return max(1, int(getattr(self.project, "num_audio_tracks", 1)))

    def add_audio_track(self):
        self.project.num_audio_tracks = self.lane_count() + 1
        self.refresh()

    def remove_audio_track(self):
        n = self.lane_count()
        if n <= 1:
            return
        last = n - 1
        if any(a.track == last for a in self.project.audio_clips):
            return
        self.project.num_audio_tracks = n - 1
        self.refresh()

    # ── Preview ──────────────────────────────────────────────
    def _preview_at_cursor(self):
        if callable(self.preview_clip_at):
            sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
            self.preview_clip_at(sec)

    # ── Magnetic track ───────────────────────────────────────
    def is_magnetic(self, track_index: int = 0) -> bool:
        return self._magnetic_tracks.get(track_index, True)

    def toggle_magnetic(self, track_index: int = 0):
        self._magnetic_tracks[track_index] = not self.is_magnetic(track_index)
        if self.is_magnetic(track_index):
            self._magnetize_track(track_index)
        self.refresh()

    def _magnetize_track(self, track_index: int = 0):
        track_clips = [
            c for c in self.project.clips
            if getattr(c, "track", 0) == track_index
        ]
        if not track_clips:
            return

        dragged = next(
            (c for c in track_clips if c.id == self._dragged_clip_id), None
        )
        others = sorted(
            (c for c in track_clips if c is not dragged),
            key=lambda c: c.timeline_start,
        )

        if dragged is not None:
            pos = len(others)
            for i, other in enumerate(others):
                if dragged.timeline_start < other.timeline_start + other.duration * 0.5:
                    pos = i
                    break
            ordered = others[:pos] + [dragged] + others[pos:]
        else:
            ordered = others

        cursor = 0.0
        for clip in ordered:
            clip.timeline_start = cursor
            cursor += clip.duration

    # ── Ripple move ──────────────────────────────────────────
    def begin_ripple(self, clip_item: ClipItem):
        self._sync_dicts_from_scene()
        self._ripple_active = True
        self._ripple_base_x = clip_item.pos().x()
        self._ripple_snapshot = {}
        moved = clip_item.clip
        track = getattr(moved, "track", 0)
        for other in self.project.clips:
            if other is moved or getattr(other, "track", 0) != track:
                continue
            if other.timeline_start > moved.timeline_start:
                self._ripple_snapshot[other.id] = other.timeline_start

    def update_ripple(self, clip_item: ClipItem):
        if not self._ripple_active:
            return
        delta_t = (clip_item.pos().x() - self._ripple_base_x) / self.pps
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

    def end_ripple(self):
        self._ripple_active = False
        self._ripple_snapshot = {}
        self._ripple_base_x = 0.0

    # ── Split video & audio ──────────────────────────────────
    def split_clip(self, clip: Clip, sec: float) -> Optional[Clip]:
        dur = clip.duration
        offset = sec - clip.timeline_start
        if offset < 0.05 or (dur - offset) < 0.05:
            return None

        split_src = clip.source_in + (clip.source_out - clip.source_in) * (offset / dur)
        right = copy.copy(clip)
        right.id = str(uuid.uuid4())
        right.timeline_start = sec
        right.source_in = split_src
        right.source_out = clip.source_out
        clip.source_out = split_src

        idx = self.project.clips.index(clip)
        self.project.clips.insert(idx + 1, right)
        return right

    def split_audio(self, ac: AudioClip, sec: float) -> Optional[AudioClip]:
        dur = ac.duration
        offset = sec - ac.timeline_start
        if offset < 0.05 or (dur - offset) < 0.05:
            return None

        split_src = ac.source_in + (ac.source_out - ac.source_in) * (offset / dur)
        right = copy.copy(ac)
        right.id = str(uuid.uuid4())
        right.timeline_start = sec
        right.source_in = split_src
        right.source_out = ac.source_out
        ac.source_out = split_src

        idx = self.project.audio_clips.index(ac)
        self.project.audio_clips.insert(idx + 1, right)
        return right

    def split_at_cursor(self) -> bool:
        sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
        selected = self.scene.selectedItems()
        did_split = False

        if selected:
            audio_by_id = {a.id: a for a in self.project.audio_clips}
            clip_by_id = {c.id: c for c in self.project.clips}
            for item in selected:
                if isinstance(item, ClipItem):
                    if self.split_clip(item.clip, sec) is not None:
                        did_split = True
                elif isinstance(item, AudioBlockItem):
                    if item.audio_clip_id in audio_by_id:
                        if self.split_audio(audio_by_id[item.audio_clip_id], sec) is not None:
                            did_split = True
                    elif item.clip_id in clip_by_id:
                        if self.split_clip(clip_by_id[item.clip_id], sec) is not None:
                            did_split = True

        if not did_split:
            for c in list(self.project.clips):
                if self.split_clip(c, sec) is not None:
                    did_split = True
            for ac in list(self.project.audio_clips):
                if self.split_audio(ac, sec) is not None:
                    did_split = True

        if did_split:
            self.refresh()
            self._preview_at_cursor()
        return did_split

    def delete_selected(self):
        selected = self.scene.selectedItems()
        if not selected:
            return
        clip_ids = {item.clip.id for item in selected if isinstance(item, ClipItem)}
        audio_ids = {
            item.audio_clip_id for item in selected
            if isinstance(item, AudioBlockItem) and item.audio_clip_id
        }
        detach_ids = {
            item.clip_id for item in selected
            if isinstance(item, AudioBlockItem) and item.clip_id
        }
        if clip_ids:
            self.project.clips = [c for c in self.project.clips if c.id not in clip_ids]
        if audio_ids:
            self.project.audio_clips = [a for a in self.project.audio_clips if a.id not in audio_ids]
        for c in self.project.clips:
            if c.id in detach_ids:
                c.audio_detached = True
        self.refresh()
        self._preview_at_cursor()

    # ── Refresh ──────────────────────────────────────────────
    def _sync_dicts_from_scene(self):
        self._items_by_clip_id = {}
        self._items_by_audio_id = {}
        self._clip_audio_by_id = {}
        for item in self.scene.items():
            if isinstance(item, ClipItem):
                self._items_by_clip_id[item.clip.id] = item
            elif isinstance(item, AudioBlockItem):
                if item.audio_clip_id:
                    self._items_by_audio_id[item.audio_clip_id] = item
                elif item.clip_id:
                    self._clip_audio_by_id[item.clip_id] = item

    def refresh(self):
        if not self._ripple_active:
            tracks = {getattr(c, "track", 0) for c in self.project.clips} | {0}
            for t in tracks:
                if self.is_magnetic(t):
                    self._magnetize_track(t)
            self._dragged_clip_id = None

        self._sync_dicts_from_scene()

        current_video_ids = {c.id for c in self.project.clips}
        current_audio_ids = {a.id for a in self.project.audio_clips}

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

        for clip in self.project.clips:
            item = self._items_by_clip_id.get(clip.id)
            if item is None:
                item = ClipItem(clip, self, self.pps)
                self.scene.addItem(item)
                self._items_by_clip_id[clip.id] = item
            else:
                tx = clip.timeline_start * self.pps
                tw = max(36.0, clip.duration * self.pps)
                if item.pos().x() != tx or item.pos().y() != TRACK_Y:
                    item.setPos(tx, TRACK_Y)
                if abs(item.rect().width() - tw) > 0.5:
                    item.setRect(0, 0, tw, CLIP_H)

            if not clip.audio_detached:
                audio_item = self._clip_audio_by_id.get(clip.id)
                label = clip.source.split("/")[-1].split("\\")[-1][:8]
                if audio_item is None:
                    audio_item = AudioBlockItem(
                        clip.timeline_start,
                        clip.duration,
                        self.pps,
                        label=label,
                        clip_id=clip.id,
                        y=AUDIO_Y,
                        source=clip.source,
                        source_in=clip.source_in,
                        source_out=clip.source_out,
                    )
                    self.scene.addItem(audio_item)
                    self._clip_audio_by_id[clip.id] = audio_item
                else:
                    tx = clip.timeline_start * self.pps
                    tw = max(30.0, clip.duration * self.pps)
                    if audio_item.pos().x() != tx:
                        audio_item.setPos(tx, AUDIO_Y)
                    if abs(audio_item.rect().width() - tw) > 0.5:
                        audio_item.setRect(0, 0, tw, AUDIO_H)
                    if (audio_item.source_in != clip.source_in or
                            audio_item.source_out != clip.source_out):
                        audio_item.update_source_range(
                            clip.source_in, clip.source_out)
                item.audio_item = audio_item
            else:
                audio_item = self._clip_audio_by_id.pop(clip.id, None)
                if audio_item is not None:
                    self.scene.removeItem(audio_item)
                item.audio_item = None

        for ac in self.project.audio_clips:
            lane = ac.track if ac.track is not None else 0
            y = AUDIO_Y + lane * AUDIO_LANE_HEIGHT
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
                )
                self.scene.addItem(item)
                self._items_by_audio_id[ac.id] = item
            else:
                tx = ac.timeline_start * self.pps
                tw = max(30.0, ac.duration * self.pps)
                if item.pos().x() != tx or item.pos().y() != y:
                    item.setPos(tx, y)
                if abs(item.rect().width() - tw) > 0.5:
                    item.setRect(0, 0, tw, AUDIO_H)
                if item.track_index != lane:
                    item.track_index = lane
                if (item.source_in != ac.source_in or
                        item.source_out != ac.source_out):
                    item.update_source_range(ac.source_in, ac.source_out)

        total = self.total_duration()
        scene_w = max(800.0, (total + 5.0) * self.pps)
        scene_h = max(400.0,
                      AUDIO_Y + self.lane_count() * AUDIO_LANE_HEIGHT + 40.0)
        self.scene.setSceneRect(0, 0, scene_w, scene_h)

        self._ruler.setRect(0, 0, scene_w, RULER_H)
        self._ruler.setPos(0, 0)

        self.refresh_cursor()

    def refresh_cursor(self):
        scene_h = self.scene.sceneRect().height()
        self._cursor_item.setRect(0, 0, 2, max(1.0, scene_h - RULER_H))
        self._cursor_item.setPos(self.cursor_x, RULER_H)

        sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
        total = self.total_duration()
        if callable(self.on_cursor_moved):
            self.on_cursor_moved(sec, total)

    # ── Snapping ─────────────────────────────────────────────
    def _snap_threshold_scene(self) -> float:
        z = self.zoom
        return 8.0 / z if z > 0 else 8.0

    def _snap_candidates_x(self, exclude_items=()) -> list[float]:
        excluded = set(exclude_items)
        xs: list[float] = [0.0]
        if self.cursor_x > 0:
            xs.append(self.cursor_x)
        for item in self.scene.items():
            if item in excluded or not isinstance(item, (ClipItem, AudioBlockItem)):
                continue
            x = item.pos().x()
            w = item.rect().width()
            xs.append(x)
            xs.append(x + w)
            if isinstance(item, ClipItem):
                xs.append(x + w / 2.0)
        return xs

    def snap_clip(self, clip_item: ClipItem, threshold_px: Optional[float] = None):
        self._dragged_clip_id = clip_item.clip.id
        threshold = (self._snap_threshold_scene()
                     if threshold_px is None else threshold_px)

        exclude = [clip_item]
        if getattr(clip_item, "audio_item", None) is not None:
            exclude.append(clip_item.audio_item)
        candidates = self._snap_candidates_x(exclude)

        best_delta = threshold
        snap_x: Optional[float] = None
        new_x: Optional[float] = None

        left = clip_item.pos().x()
        w = clip_item.rect().width()
        right = left + w
        center = left + w / 2.0

        for cx in candidates:
            for edge, offset in ((left, 0.0), (right, w), (center, w / 2.0)):
                d = abs(edge - cx)
                if d < best_delta:
                    best_delta = d
                    snap_x = cx
                    new_x = cx - offset

        if new_x is not None and new_x >= -1e-6:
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

        for cx in candidates:
            for edge, offset in ((left, 0.0), (right, w)):
                d = abs(edge - cx)
                if d < best_delta:
                    best_delta = d
                    snap_x = cx
                    new_x = cx - offset

        if new_x is not None and new_x >= -1e-6:
            audio_item.setPos(max(0.0, new_x), audio_item.pos().y())

        if snap_x is not None:
            self.snap_line.setLine(snap_x, RULER_H, snap_x,
                                   self.scene.sceneRect().height())
            self.snap_line.setVisible(True)
        else:
            self.snap_line.setVisible(False)
        self._ruler.update()
        self.snap_hline.setVisible(False)

    # ── Separate audio ───────────────────────────────────────
    def _find_free_audio_lane(self, start: float, end: float) -> int:
        lane = 0
        while lane < 100:
            overlapped = any(
                (a.track if a.track is not None else 0) == lane and
                not (a.timeline_start + a.duration <= start or
                     a.timeline_start >= end)
                for a in self.project.audio_clips
            )
            if not overlapped:
                return lane
            lane += 1
        return self.lane_count()

    def separate_audio(self, clip: Clip):
        if clip.audio_detached:
            return
        end = clip.timeline_start + clip.duration
        lane = self._find_free_audio_lane(clip.timeline_start, end)
        if lane >= self.lane_count():
            self.project.num_audio_tracks = lane + 1

        new_audio = AudioClip(
            id=str(uuid.uuid4()),
            source_clip_id=clip.id,
            source=clip.source,
            timeline_start=clip.timeline_start,
            source_in=clip.source_in,
            source_out=clip.source_out,
            volume=1.0,
            muted=False,
            track=lane,
        )
        self.project.audio_clips.append(new_audio)
        clip.audio_detached = True
        self.refresh()

    # ── Events ───────────────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            item = self.itemAt(event.position().toPoint())

            if pos.y() < RULER_H or item is self._cursor_item:
                self._scrubbing = True
                self.cursor_x = max(0.0, pos.x())
                self.refresh_cursor()
                self._preview_at_cursor()
                event.accept()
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

    def mouseReleaseEvent(self, event):
        if self._scrubbing and event.button() == Qt.MouseButton.LeftButton:
            self._scrubbing = False
            event.accept()
            return

        super().mouseReleaseEvent(event)

        self.snap_line.setVisible(False)
        self.snap_hline.setVisible(False)
        self._ruler.update()
        self.end_ripple()

        if self._dragged_clip_id is not None:
            item = self._items_by_clip_id.get(self._dragged_clip_id)
            if item is not None:
                item.clip.timeline_start = max(0.0, item.pos().x() / self.pps)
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
            self.toggle_magnetic(0)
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

        menu.addSeparator()
        mag_on = self.is_magnetic(0)
        act_mag = menu.addAction(f"Magnetic Track ({'ON' if mag_on else 'OFF'})")
        act_mag.triggered.connect(lambda: self.toggle_magnetic(0))

        menu.exec(event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta == 0:
                super().wheelEvent(event)
                return
            factor = 1.15 if delta > 0 else 1.0 / 1.15
            current = self.zoom
            target = max(0.25, min(8.0, current * factor))
            actual = target / current
            if abs(actual - 1.0) < 0.001:
                event.accept()
                return
            self.scale(actual, 1.0)
            self._ruler.update()
            event.accept()
            return
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta = event.angleDelta().y()
            hbar = self.horizontalScrollBar()
            hbar.setValue(hbar.value() - delta // 2)
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_cursor()
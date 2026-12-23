from dataclasses import dataclass, asdict, field, fields
from typing import List, Optional
import json
import os

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QPainterPath
)
from PySide6.QtWidgets import QGraphicsRectItem, QMenu
from media.media import get_thumb_async
from media.waveform import request_extract, is_ready, get_peaks

TRACK_Y = 54
CLIP_H = 62
AUDIO_Y = 128
AUDIO_H = 24

# Vertical gap between audio lanes
AUDIO_LANE_GAP = 8
AUDIO_LANE_HEIGHT = AUDIO_H + AUDIO_LANE_GAP


def _filter_dataclass_fields(cls, data: dict) -> dict:
    valid = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in valid}


# ────────────────────────────────────────────────────────────
# Dataclasses
# ────────────────────────────────────────────────────────────
@dataclass
class Clip:
    id: str
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    track: int = 0                              # NEW: video lane (0 = default)
    transition_after: Optional[dict] = None
    audio_detached: bool = False

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in


@dataclass
class AudioClip:
    id: str
    source_clip_id: str
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    volume: float = 1.0
    muted: bool = False
    track: Optional[int] = None

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in


@dataclass
class Project:
    version: str = "1.0"
    resolution: tuple = (1920, 1080)
    fps: int = 30
    clips: List[Clip] = field(default_factory=list)
    audio_clips: List[AudioClip] = field(default_factory=list)
    num_audio_tracks: int = 1

    def save(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, path: str):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        clips = []
        for c in data.get("clips", []):
            filtered = _filter_dataclass_fields(Clip, c)
            try:
                clips.append(Clip(**filtered))
            except TypeError as e:
                print(f"[Project.load] clip inválido, ignorado: {e}")

        audio_clips = []
        for a in data.get("audio_clips", []):
            filtered = _filter_dataclass_fields(AudioClip, a)
            try:
                audio_clips.append(AudioClip(**filtered))
            except TypeError as e:
                print(f"[Project.load] audio inválido, ignorado: {e}")

        return cls(
            version=data.get("version", "1.0"),
            resolution=tuple(data.get("resolution", (1920, 1080))),
            fps=data.get("fps", 30),
            clips=clips,
            audio_clips=audio_clips,
            num_audio_tracks=data.get("num_audio_tracks", 1),
        )


# ────────────────────────────────────────────────────────────
# Video clip item
# ────────────────────────────────────────────────────────────
class ClipItem(QGraphicsRectItem):
    def __init__(self, clip: Clip, timeline_view, pps: float):
        super().__init__()
        self.clip = clip
        self.timeline_view = timeline_view
        self.pps = pps
        self.audio_item = None

        w = max(36.0, clip.duration * pps)
        self.setRect(0, 0, w, CLIP_H)
        self.setPos(clip.timeline_start * pps, TRACK_Y)
        self.setBrush(QBrush(QColor("#1c1830")))
        self.setPen(QPen(QColor("#322b52"), 1.5))
        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(2)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()

        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawRoundedRect(r, 6, 6)

        painter.save()
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        painter.setClipPath(path)

        thumb_h = int(CLIP_H)
        thumb_w = int(thumb_h * 16 / 9)
        x = 0.0
        while x < r.width():
            t = self.clip.source_in + (x / max(1.0, self.pps))
            t = min(t, self.clip.source_out - 0.05)
            pix = get_thumb_async(
                self.clip.source, t, thumb_w, thumb_h, self.timeline_view
            )
            if not pix.isNull():
                painter.drawPixmap(int(x), 0, pix)
            x += thumb_w

        painter.fillRect(r, QColor(0, 0, 0, 35))
        painter.restore()

        # Speaker badge
        bx = r.width() / 2 - 12
        by = r.height() / 2 - 12
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 165))
        painter.drawRoundedRect(QRectF(bx, by, 24, 24), 6, 6)

        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(bx + 8, by + 10), QPointF(bx + 8, by + 15))
        painter.drawLine(QPointF(bx + 11, by + 8), QPointF(bx + 11, by + 17))
        painter.drawLine(QPointF(bx + 14, by + 11), QPointF(bx + 14, by + 14))
        painter.drawArc(QRectF(bx + 14, by + 8, 6, 9), -45 * 16, 90 * 16)

        if self.isSelected():
            painter.setPen(QPen(QColor("#9b6bff"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)

    # NEW: Shift at press time → enter ripple mode
    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.timeline_view.begin_ripple(self)

    # CHANGED: snap + ripple during drag
    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self.timeline_view.snap_clip(self)
        if getattr(self.timeline_view, "_ripple_active", False):
            self.timeline_view.update_ripple(self)
        self.timeline_view.refresh_cursor()

    # CHANGED: end ripple + magnetic track (only if not ripple)
    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.clip.timeline_start = max(0.0, self.pos().x() / self.pps)
        if self.timeline_view.snap_line is not None:
            self.timeline_view.snap_line.setVisible(False)

        was_ripple = getattr(self.timeline_view, "_ripple_active", False)
        self.timeline_view.end_ripple()

        # Magnetic track: pack from 0 unless user used ripple (wants gaps)
        if not was_ripple:
            track = getattr(self.clip, "track", 0)
            if self.timeline_view.is_magnetic(track):
                self.timeline_view._magnetize_track(track)
                self.timeline_view.refresh()

    def contextMenuEvent(self, event):
        menu = QMenu()
        separate_audio_action = menu.addAction("Separar audio")
        if self.clip.audio_detached:
            separate_audio_action.setEnabled(False)
            separate_audio_action.setText("Audio ya separado")

        action = menu.exec(event.screenPos())
        if action == separate_audio_action:
            self.timeline_view.separate_audio(self.clip)


# ────────────────────────────────────────────────────────────
# Audio block item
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
    ):
        super().__init__()
        self.pps = pps
        self.clip_id = clip_id
        self.audio_clip_id = audio_clip_id
        self.track_index = track_index

        self.source = source
        self.source_in = source_in
        self.source_out = source_out if source_out is not None else (source_in + dur)
        self._peaks = None
        self._peaks_bucket_count = None

        w = max(30.0, dur * pps)
        self.setRect(0, 0, w, AUDIO_H)
        self.setPos(start * pps, y)

        self.label = label
        self.setBrush(QBrush(QColor("#2c3c8f")))
        self.setPen(QPen(QColor("#4d64d6"), 1))
        self.setZValue(2)

        if self.audio_clip_id:
            self.setFlags(
                QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable |
                QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable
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
        if self._peaks is not None and self._peaks_bucket_count == num_buckets:
            return self._peaks
        if not self.source:
            return []
        if not is_ready(self.source):
            request_extract(self.source)
            return []
        peaks = get_peaks(self.source, num_buckets, self.source_in, self.source_out)
        self._peaks = peaks
        self._peaks_bucket_count = num_buckets
        return peaks

    # CHANGED: snap X to clip edges AND snap Y to nearest audio lane
    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if not self.audio_clip_id:
            return
        views = self.scene().views() if self.scene() else []
        if not views:
            return
        timeline = views[0]
        timeline.snap_audio(self, event)

        # NEW: snap Y to nearest audio lane during drag
        y = self.pos().y()
        snapped_lane = max(0, round((y - AUDIO_Y) / AUDIO_LANE_HEIGHT))
        snapped_y = AUDIO_Y + snapped_lane * AUDIO_LANE_HEIGHT
        if abs(self.pos().y() - snapped_y) > 0.5:
            self.setPos(self.pos().x(), snapped_y)

        timeline.refresh_cursor()

    # CHANGED: compute lane with round() + auto-extend num_audio_tracks
    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        views = self.scene().views() if self.scene() else []
        if views and views[0].snap_line is not None:
            views[0].snap_line.setVisible(False)
        if views and getattr(views[0], "snap_hline", None) is not None:
            views[0].snap_hline.setVisible(False)

        if self.clip_id:
            return

        if self.audio_clip_id and views:
            timeline = views[0]
            audio = next(
                (a for a in timeline.project.audio_clips
                 if a.id == self.audio_clip_id),
                None
            )
            if audio:
                audio.timeline_start = max(0.0, self.pos().x() / self.pps)
                lane = max(0, round((self.pos().y() - AUDIO_Y) / AUDIO_LANE_HEIGHT))
                if lane >= timeline.lane_count():
                    timeline.project.num_audio_tracks = lane + 1
                audio.track = lane
                timeline.refresh()

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect()

        painter.setBrush(self.brush())
        painter.setPen(self.pen())
        painter.drawRoundedRect(r, 5, 5)

        # Waveform
        num_buckets = min(300, max(20, int(r.width() / 3)))
        peaks = self._compute_peaks(num_buckets)
        has_waveform = bool(peaks) and any(p > 0.01 for p in peaks)

        if has_waveform:
            painter.save()
            clip_path = QPainterPath()
            clip_path.addRoundedRect(r, 5, 5)
            painter.setClipPath(clip_path)

            center_y = r.center().y()
            max_h = r.height() * 0.75
            bar_w = r.width() / len(peaks)

            wave_pen = QPen(QColor("#a5b4fc"), max(1.0, bar_w * 0.6))
            painter.setPen(wave_pen)

            for i, peak in enumerate(peaks):
                x = r.left() + (i + 0.5) * bar_w
                h = max(1.0, peak * max_h / 2)
                painter.drawLine(QPointF(x, center_y - h),
                                 QPointF(x, center_y + h))

            painter.restore()

        # Label
        if self.label:
            lw = min(r.width() - 8, 92)
            if lw > 20:
                label_rect = QRectF(r.left() + 4, r.top() + 2, lw, 14)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, 130))
                painter.drawRoundedRect(label_rect, 3, 3)
                painter.setPen(QPen(QColor("#e5e7eb")))
                painter.setFont(QFont("Segoe UI", 7))
                painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, self.label)

        # Selection
        if self.isSelected():
            painter.setPen(QPen(QColor("#9b6bff"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
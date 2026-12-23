# timeline.py
# Línea de tiempo (reconstruido)
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPen, QBrush, QColor, QPainter, QFont, QImage, QPixmap
)
from PySide6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsLineItem,
    QGraphicsRectItem, QGraphicsSimpleTextItem
)

from clips import (
    Clip, AudioClip, ClipItem, AudioBlockItem,
    TRACK_Y, CLIP_H, AUDIO_Y, AUDIO_H,
    AUDIO_LANE_HEIGHT, AUDIO_LANE_GAP,
)

# ────────────────────────────────────────────────────────────
# Constantes exportadas (las usa editor.py)
# ────────────────────────────────────────────────────────────
PPS_DEFAULT = 50          # píxeles por segundo
RULER_H = 24              # altura de la regla de tiempo


def fmt_time(sec: float) -> str:
    """Convierte segundos a 'M:SS'."""
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


# ────────────────────────────────────────────────────────────
# Regla de tiempo (dibujo de la parte superior)
# ────────────────────────────────────────────────────────────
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

        # línea inferior
        painter.setPen(QPen(QColor("#2a2540"), 1))
        painter.drawLine(QPointF(r.left(), r.bottom()),
                         QPointF(r.right(), r.bottom()))

        pps = self.timeline_view.pps
        if pps <= 0:
            return

        # paso adaptativo: cuanto más zoom, más marcas
        if pps >= 200:
            major, minor = 1.0, 0.2
        elif pps >= 100:
            major, minor = 2.0, 0.5
        elif pps >= 50:
            major, minor = 5.0, 1.0
        elif pps >= 20:
            major, minor = 10.0, 2.0
        else:
            major, minor = 30.0, 5.0

        painter.setFont(QFont("Segoe UI", 7))
        left = r.left()
        right = r.right()

        # marcas menores
        t0 = int(left / (pps * minor)) * minor
        t = t0
        while t * pps <= right:
            x = t * pps
            if x >= left:
                painter.setPen(QPen(QColor("#3a3560"), 1))
                painter.drawLine(QPointF(x, r.bottom() - 4),
                                 QPointF(x, r.bottom()))
            t += minor

        # marcas mayores + etiquetas
        t = int(left / (pps * major)) * major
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


# ────────────────────────────────────────────────────────────
# Vista principal de la línea de tiempo
# ────────────────────────────────────────────────────────────
class TimelineView(QGraphicsView):
    def __init__(self, project, preview, on_cursor_moved, preview_clip_at):
        super().__init__()

        self.project = project
        self.preview = preview
        self.on_cursor_moved = on_cursor_moved
        self.preview_clip_at = preview_clip_at

        self.pps = float(PPS_DEFAULT)
        self.cursor_x = 0.0

        # Líneas de snapping (se muestran/ocultan en snap_*)
        self.snap_line: Optional[QGraphicsLineItem] = None
        self.snap_hline: Optional[QGraphicsLineItem] = None

        # Escena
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

        # Cabezal (playhead)
        self._cursor_item = QGraphicsRectItem(0, 0, 1, 1)
        self._cursor_item.setBrush(QBrush(QColor("#ffffff")))
        self._cursor_item.setPen(QPen(QColor("#9b6bff"), 1))
        self._cursor_item.setZValue(10)
        self.scene.addItem(self._cursor_item)

        # Regla de tiempo (encima de todo)
        self._ruler = _RulerItem(self)
        self.scene.addItem(self._ruler)

        # Líneas de snapping
        self.snap_line = QGraphicsLineItem()
        self.snap_line.setPen(QPen(QColor("#9b6bff"), 1, Qt.PenStyle.DashLine))
        self.snap_line.setZValue(9)
        self.snap_line.setVisible(False)
        self.scene.addItem(self.snap_line)

        self.snap_hline = QGraphicsLineItem()
        self.snap_hline.setPen(QPen(QColor("#9b6bff"), 1, Qt.PenStyle.DashLine))
        self.snap_hline.setZValue(9)
        self.snap_hline.setVisible(False)
        self.scene.addItem(self.snap_hline)

        # Render inicial
        self.refresh()

    # ────────────────────────────────────────────────────────
    # API pública
    # ────────────────────────────────────────────────────────
    def total_duration(self) -> float:
        return max(
            (c.timeline_start + c.duration for c in self.project.clips),
            default=0.0
        )

    def lane_count(self) -> int:
        return max(1, int(getattr(self.project, "num_audio_tracks", 1)))

    def add_audio_track(self):
        self.project.num_audio_tracks = self.lane_count() + 1
        self.refresh()

    def remove_audio_track(self):
        n = self.lane_count()
        if n <= 1:
            return
        last_index = n - 1
        # ¿hay algún AudioClip en la última pista?
        busy = any(a.track == last_index for a in self.project.audio_clips)
        if busy:
            return
        self.project.num_audio_tracks = n - 1
        self.refresh()

    # ────────────────────────────────────────────────────────
    # Refresco
    # ────────────────────────────────────────────────────────
    def refresh(self):
        # borrar items excepto cabezal, regla y snapping
        for item in list(self.scene.items()):
            if item in (self._cursor_item, self._ruler,
                        self.snap_line, self.snap_hline):
                continue
            self.scene.removeItem(item)

        # ancho total: duración + margen
        total = self.total_duration()
        scene_w = max(800.0, (total + 5.0) * self.pps)
        scene_h = max(
            400.0,
            AUDIO_Y + self.lane_count() * AUDIO_LANE_HEIGHT + 40.0
        )
        self.scene.setSceneRect(0, 0, scene_w, scene_h)

        # clips de video
        for clip in self.project.clips:
            item = ClipItem(clip, self, self.pps)
            item.setPos(clip.timeline_start * self.pps, TRACK_Y)
            self.scene.addItem(item)

            # audio asociado (si existe)
            if not clip.audio_detached:
                audio_item = AudioBlockItem(
                    clip.timeline_start,
                    clip.duration,
                    self.pps,
                    label=clip.source.split("/")[-1].split("\\")[-1][:8],
                    clip_id=clip.id,
                    y=AUDIO_Y,
                    source=clip.source,
                    source_in=clip.source_in,
                    source_out=clip.source_out,
                )
                self.scene.addItem(audio_item)
                item.audio_item = audio_item

        # audio clips separados (con pista)
        for ac in self.project.audio_clips:
            lane = ac.track if ac.track is not None else 0
            y = AUDIO_Y + lane * AUDIO_LANE_HEIGHT
            audio_item = AudioBlockItem(
                ac.timeline_start,
                ac.duration,
                self.pps,
                label=ac.source.split("/")[-1].split("\\")[-1][:8],
                clip_id=None,
                audio_clip_id=ac.id,
                y=y,
                track_index=lane,
                source=ac.source,
                source_in=ac.source_in,
                source_out=ac.source_out,
            )
            self.scene.addItem(audio_item)

        # regla encima
        self._ruler.setRect(0, 0, scene_w, RULER_H)
        self._ruler.setPos(0, 0)

        # cabezal
        self._update_cursor_geometry(scene_h)
        self.refresh_cursor()

    def _update_cursor_geometry(self, scene_h: float):
        self._cursor_item.setRect(0, 0, 2, scene_h - RULER_H)
        self._cursor_item.setPos(self.cursor_x, RULER_H)

    def refresh_cursor(self):
        scene_h = self.scene.sceneRect().height()
        self._cursor_item.setRect(0, 0, 2, scene_h - RULER_H)
        self._cursor_item.setPos(self.cursor_x, RULER_H)

        # notificar al editor
        sec = self.cursor_x / self.pps if self.pps > 0 else 0.0
        total = self.total_duration()
        if callable(self.on_cursor_moved):
            self.on_cursor_moved(sec, total)

    # ────────────────────────────────────────────────────────
    # Snapping
    # ────────────────────────────────────────────────────────
    def _snap_candidates_x(self, exclude_item=None):
        """Devuelve lista de x (px) donde un clip puede encajar."""
        xs = [0.0]
        for item in self.scene.items():
            if item is exclude_item:
                continue
            if not isinstance(item, QGraphicsRectItem):
                continue
            if item in (self._cursor_item, self._ruler,
                        self.snap_line, self.snap_hline):
                continue
            r = item.sceneBoundingRect()
            # solo clips de video o audio (no la regla)
            if r.top() < RULER_H:
                continue
            xs.append(r.left())
            xs.append(r.right())
        # también el cabezal
        xs.append(self.cursor_x)
        return xs

    def snap_clip(self, clip_item: ClipItem, threshold_px: float = 8.0):
        """Ajusta la posición del clip a los bordes más cercanos."""
        r = clip_item.sceneBoundingRect()
        candidates = self._snap_candidates_x(exclude_item=clip_item)

        best_left = None
        best_delta = threshold_px
        for cx in candidates:
            d = abs(r.left() - cx)
            if d < best_delta:
                best_delta = d
                best_left = cx

        best_right = None
        best_delta_r = threshold_px
        for cx in candidates:
            d = abs(r.right() - cx)
            if d < best_delta_r:
                best_delta_r = d
                best_right = cx

        new_x = None
        snap_x = None
        if best_left is not None and best_left < 0:
            new_x = best_left
            snap_x = best_left
        elif best_left is not None and (best_right is None or
                                        best_delta <= best_delta_r):
            new_x = best_left
            snap_x = best_left
        elif best_right is not None:
            new_x = best_right - r.width()
            snap_x = best_right

        if new_x is not None and new_x >= 0:
            clip_item.setPos(new_x, clip_item.pos().y())

        if snap_x is not None:
            self.snap_line.setLine(snap_x, RULER_H, snap_x,
                                   self.scene.sceneRect().height())
            self.snap_line.setVisible(True)
        else:
            self.snap_line.setVisible(False)

    def snap_audio(self, audio_item: AudioBlockItem, event=None,
                   threshold_px: float = 8.0):
        """Snapping horizontal (eje X) para bloques de audio."""
        r = audio_item.sceneBoundingRect()
        candidates = self._snap_candidates_x(exclude_item=audio_item)

        best_left = None
        best_delta = threshold_px
        for cx in candidates:
            d = abs(r.left() - cx)
            if d < best_delta:
                best_delta = d
                best_left = cx

        if best_left is not None and best_left >= 0:
            audio_item.setPos(best_left, audio_item.pos().y())
            self.snap_line.setLine(best_left, RULER_H, best_left,
                                   self.scene.sceneRect().height())
            self.snap_line.setVisible(True)
        else:
            self.snap_line.setVisible(False)

        # (opcional) snapping horizontal a la pista más cercana
        # lo dejamos simple: no forzamos y
        self.snap_hline.setVisible(False)

    # ────────────────────────────────────────────────────────
    # Separar audio (menú contextual de ClipItem)
    # ────────────────────────────────────────────────────────
    def separate_audio(self, clip: Clip):
        if clip.audio_detached:
            return

        # crear un AudioClip nuevo a partir del clip de video
        new_audio = AudioClip(
            id=str(__import__("uuid").uuid4()),
            source_clip_id=clip.id,
            source=clip.source,
            timeline_start=clip.timeline_start,
            source_in=clip.source_in,
            source_out=clip.source_out,
            volume=1.0,
            muted=False,
            track=0,
        )
        self.project.audio_clips.append(new_audio)
        clip.audio_detached = True

        self.refresh()

    # ────────────────────────────────────────────────────────
    # Eventos
    # ────────────────────────────────────────────────────────
    def mousePressEvent(self, event):
        # clic izquierdo en el fondo → mover cabezal
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            if pos.y() >= RULER_H:
                # solo si no se está clicando un item
                item = self.itemAt(event.position().toPoint())
                if item is None or item in (
                    self._cursor_item, self._ruler,
                    self.snap_line, self.snap_hline
                ):
                    self.cursor_x = max(0.0, pos.x())
                    self.refresh_cursor()
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            factor = 1.15 if delta > 0 else 1 / 1.15
            new_pps = self.pps * factor
            new_pps = max(5.0, min(2000.0, new_pps))
            if new_pps != self.pps:
                # mantener el tiempo bajo el mouse
                pos = self.mapToScene(event.position().toPoint())
                old_time = pos.x() / self.pps
                self.pps = new_pps
                self.scale(factor, 1.0)
                new_pos_x = old_time * self.pps
                self.centerOn(new_pos_x,
                              self.scene.sceneRect().center().y())
                self._ruler.update()
                self.refresh()
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_cursor()
import math
import subprocess
import shutil
import os
import cv2
import ctypes
from PySide6.QtCore import (
    Qt,
    QObject,
    QRunnable,
    QThreadPool,
    Signal
)
from debugger import info
from PySide6.QtGui import QImage, QPixmap

from PySide6.QtWidgets import (
    QLabel,
    QSizePolicy
)
from numpy import clip

from PySide6.QtCore import QRectF, QPointF

from PySide6.QtGui import QPainter, QPen, QBrush, QColor
# ============================================================
# THUMBNAIL CACHE
# ============================================================

_thumb_cache = {}
_thumb_pending = set()
_thumb_pool = QThreadPool.globalInstance()

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}

IMAGE_DEFAULT_DURATION = 5.0


def is_image_file(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in IMAGE_EXTENSIONS

# ============================================================
# MEDIA INFORMATION
# ============================================================

def probe_info(path: str):

    if is_image_file(path):
        return IMAGE_DEFAULT_DURATION, False

    duration = None
    has_audio = True

    try:
        r = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "csv=p=0",
                path
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=15
        )

        value = r.stdout.strip()

        if value:
            parsed_duration = float(value)
            if parsed_duration > 0:
                duration = parsed_duration

    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        pass

    if duration is None:
        cap = cv2.VideoCapture(path)

        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS)
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)

            if fps > 0 and frames > 0:
                duration = frames / fps

        cap.release()

    if duration is None or duration <= 0:
        raise RuntimeError(
            f"Could not determine video duration: {path}"
        )

    return duration, has_audio

# ============================================================
# ASYNC THUMBNAILS
# ============================================================

class ThumbnailSignals(QObject):
    ready = Signal(object, QImage)


class ThumbnailWorker(QRunnable):

    def __init__(self, key):
        super().__init__()
        self.key = key
        self.signals = ThumbnailSignals()

    def run(self):
        path, time_sec, w, h = self.key

        if is_image_file(path):
            img = QImage(path)

            if img.isNull():
                self.signals.ready.emit(self.key, QImage())
                return

            img = img.scaled(
                w,
                h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            )

            self.signals.ready.emit(self.key, img)
            return

        cap = cv2.VideoCapture(path)

        try:
            if not cap.isOpened():
                self.signals.ready.emit(self.key, QImage())
                return

            cap.set(
                cv2.CAP_PROP_POS_MSEC,
                max(0.0, time_sec) * 1000
            )

            ok, frame = cap.read()

            if not ok:
                self.signals.ready.emit(self.key, QImage())
                return

            frame = cv2.cvtColor(
                frame,
                cv2.COLOR_BGR2RGB
            )

            fh, fw, ch = frame.shape

            img = QImage(
                frame.data,
                fw,
                fh,
                ch * fw,
                QImage.Format.Format_RGB888
            ).copy()

            img = img.scaled(
                w,
                h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            )

            self.signals.ready.emit(self.key, img)

        finally:
            cap.release()


def get_thumb(path: str, time_sec: float, w=160, h=90) -> QPixmap:
    key = (path, round(time_sec, 1), w, h)

    if key in _thumb_cache:
        return _thumb_cache[key]

    if is_image_file(path):
        img = QImage(path)

        if img.isNull():
            return QPixmap()

        pix = QPixmap.fromImage(img).scaled(
            w,
            h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation
        )

        _thumb_cache[key] = pix
        return pix

    cap = cv2.VideoCapture(path)

    try:
        cap.set(
            cv2.CAP_PROP_POS_MSEC,
            max(0.0, time_sec) * 1000
        )

        ok, frame = cap.read()

        if not ok:
            return QPixmap()

        frame = cv2.cvtColor(
            frame,
            cv2.COLOR_BGR2RGB
        )

        fh, fw, ch = frame.shape

        img = QImage(
            frame.data,
            fw,
            fh,
            ch * fw,
            QImage.Format.Format_RGB888
        ).copy()

        pix = QPixmap.fromImage(img).scaled(
            w,
            h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation
        )

        _thumb_cache[key] = pix
        return pix

    finally:
        cap.release()

def get_thumb_async(path, time_sec, w, h, timeline_view):
    key = (path, round(time_sec, 1), w, h)

    if key in _thumb_cache:
        return _thumb_cache[key]

    if key not in _thumb_pending:
        _thumb_pending.add(key)

        worker = ThumbnailWorker(key)

        worker.signals.ready.connect(
            timeline_view.on_thumbnail_ready
        )

        _thumb_pool.start(worker)

    return QPixmap()



def cache_thumbnail(key, image):
    """Store an asynchronous thumbnail result in the GUI thread."""
    _thumb_pending.discard(key)

    if image.isNull():
        pix = QPixmap()
    else:
        pix = QPixmap.fromImage(image)

    _thumb_cache[key] = pix
    return pix

# ============================================================
# PREVIEW WIDGET
# ============================================================

class PreviewWidget(QLabel):

    def __init__(self, engine=None, get_resolution=None):
        super().__init__()
        self.engine = engine
        self._get_resolution = get_resolution
        self.current_clip = None
        self.dragging = False
        self.drag_start = None
        self.clip_start = None
        self._selected = False
        self._image_canvas_rect = None
        self._drag_mode = None
        self._start_canvas_rect = None
        self._image_natural_size = None
        self._snap_tolerance_px = 8.0
        self._active_guides_x = []
        self._active_guides_y = []

        self.setMouseTracking(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.setMinimumSize(320, 180)

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        self.setStyleSheet("""
            background-color: #000000;
            border: 1px solid #262140;
            border-radius: 8px;
        """)

        self._cap = None
        self._cap_path = None
        self._video_frame = None

    def _get_canvas_size(self):
        if callable(self._get_resolution):
            res = self._get_resolution()
            if res and len(res) == 2:
                w = int(res[0])
                h = int(res[1])
                if w > 0 and h > 0:
                    return w, h
        return 1920, 1080


    def _display_canvas_image(self, img: QImage):
        pix = QPixmap.fromImage(img)
        self.setPixmap(
            pix.scaled(
                max(1, self.width() - 8),
                max(1, self.height() - 8),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

    def _compute_clip_rect(self, media_width: int, media_height: int):
        width, height = self._get_canvas_size()
        self._image_natural_size = (media_width, media_height)

        if (
            self.current_clip is not None
            and self.current_clip.width is not None
            and self.current_clip.height is not None
            and self.current_clip.width > 0
            and self.current_clip.height > 0
        ):
            draw_width = max(1, round(self.current_clip.width))
            draw_height = max(1, round(self.current_clip.height))
        else:
            scale = min(
                width / media_width,
                height / media_height
            )
            draw_width = max(1, int(media_width * scale))
            draw_height = max(1, int(media_height * scale))

        x = (width - draw_width) // 2
        y = (height - draw_height) // 2
        if self.current_clip is not None:
            x += round(self.current_clip.x)
            y += round(self.current_clip.y)

        self._image_canvas_rect = QRectF(x, y, draw_width, draw_height)
        return width, height, x, y, draw_width, draw_height

    def clear_frame(self):
        self.current_clip = None
        self._selected = False
        self._drag_mode = None
        self.dragging = False
        self._start_canvas_rect = None
        self._active_guides_x = []
        self._active_guides_y = []
        self._image_canvas_rect = None
        self._image_natural_size = None
        self._video_frame = None
        self.clear()
        self.update()

    def _render_video_qimage(self, qimage: QImage):
        if qimage is None or qimage.isNull():
            return

        vid_w = qimage.width()
        vid_h = qimage.height()
        if vid_w <= 0 or vid_h <= 0:
            self._image_canvas_rect = None
            self._image_natural_size = None
            return

        width, height, x, y, draw_width, draw_height = self._compute_clip_rect(
            vid_w, vid_h
        )

        canvas = QImage(width, height, QImage.Format.Format_RGBA8888)
        canvas.fill(QColor(0, 0, 0, 255))

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(QRectF(x, y, draw_width, draw_height), qimage)
        painter.end()

        self._display_canvas_image(canvas)

    def show_video_frame(self, qimage: QImage, clip=None):
        if clip is None or clip is not self.current_clip:
            self._selected = False
            self._drag_mode = None
            self.dragging = False
            self._start_canvas_rect = None
            self._active_guides_x = []
            self._active_guides_y = []

        self.current_clip = clip
        self._video_frame = qimage
        self._render_video_qimage(qimage)

    def show_engine_frame(self, frame):
        if not frame:
            return

        width = frame.contents.width
        height = frame.contents.height
        stride = frame.contents.stride

        data = ctypes.string_at(
            frame.contents.pixels,
            stride * height
        )

        img = QImage(
            data,
            width,
            height,
            stride,
            QImage.Format.Format_RGBA8888
        ).copy()

        self._display_canvas_image(img)


    def _get_cap(self, path: str):
        if self._cap is not None and self._cap_path == path:
            return self._cap

        if self._cap is not None:
            self._cap.release()

        self._cap = cv2.VideoCapture(path)
        self._cap_path = path

        return self._cap
    def mousePressEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.current_clip is not None
        ):
            img_rect = self._get_image_widget_rect()
            corner = None
            if self._selected and img_rect is not None:
                corner = self._hit_test_corner(event.position(), img_rect)

            if corner is not None and self._image_canvas_rect is not None:
                self._drag_mode = corner
                self.dragging = True
                self.drag_start = event.position()
                self.clip_start = (
                    self.current_clip.x,
                    self.current_clip.y
                )
                self._start_canvas_rect = QRectF(self._image_canvas_rect)
            elif img_rect is not None and img_rect.contains(event.position()) and self._image_canvas_rect is not None:
                self._selected = True
                self._drag_mode = "move"
                self.dragging = True
                self.drag_start = event.position()
                self.clip_start = (
                    self.current_clip.x,
                    self.current_clip.y
                )
                self._start_canvas_rect = QRectF(self._image_canvas_rect)
            else:
                self._selected = False
                self._drag_mode = None
                self.dragging = False
                self._start_canvas_rect = None
                self._active_guides_x = []
                self._active_guides_y = []

            self.update()

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self.dragging:
            img_rect = self._get_image_widget_rect()
            if self._selected and img_rect is not None:
                corner = self._hit_test_corner(event.position(), img_rect)
                if corner in ("tl", "br"):
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif corner in ("tr", "bl"):
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                elif img_rect.contains(event.position()):
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
            elif self.current_clip is not None and img_rect is not None and img_rect.contains(event.position()):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

            super().mouseMoveEvent(event)
            return

        if self.current_clip is None or self._start_canvas_rect is None:
            return

        pm_rect = self._get_pixmap_rect()
        if pm_rect is None:
            return

        canvas_w, canvas_h = self._get_canvas_size()
        scale_x = float(canvas_w) / pm_rect.width()
        scale_y = float(canvas_h) / pm_rect.height()
        delta = event.position() - self.drag_start
        dx_c = delta.x() * scale_x
        dy_c = delta.y() * scale_y

        tol_x = self._snap_tolerance_px * scale_x
        tol_y = self._snap_tolerance_px * scale_y
        targets_x, targets_y = self._get_snap_targets()
        sr = self._start_canvas_rect

        if self._drag_mode == "move":
            w = sr.width()
            h = sr.height()
            raw_left = sr.left() + dx_c
            raw_top = sr.top() + dy_c

            snap_dx, _ = self._snap_axis_points(
                (raw_left, raw_left + w / 2.0, raw_left + w),
                targets_x,
                tol_x,
            )
            snap_dy, _ = self._snap_axis_points(
                (raw_top, raw_top + h / 2.0, raw_top + h),
                targets_y,
                tol_y,
            )

            new_left = raw_left + (snap_dx if snap_dx is not None else 0.0)
            new_top = raw_top + (snap_dy if snap_dy is not None else 0.0)

            keep_existing_size = (
                self.current_clip.width is not None
                and self.current_clip.height is not None
            )
            draw_w, draw_h, base_x, base_y = self._apply_clip_canvas_rect(
                new_left, new_top, w, h, save_size=keep_existing_size
            )

            rendered_left = base_x + round(self.current_clip.x)
            rendered_top = base_y + round(self.current_clip.y)

            self._active_guides_x = self._collect_matching_guides(
                (rendered_left, rendered_left + draw_w / 2.0, rendered_left + draw_w),
                targets_x,
            )
            self._active_guides_y = self._collect_matching_guides(
                (rendered_top, rendered_top + draw_h / 2.0, rendered_top + draw_h),
                targets_y,
            )

            self.show_frame(
                self.current_clip.source,
                0,
                self.current_clip
            )
            return

        if self._drag_mode in ("tl", "tr", "bl", "br"):
            min_dim = 16.0
            if self._drag_mode == "br":
                ax, ay = sr.left(), sr.top()
                rx, ry = sr.right() + dx_c, sr.bottom() + dy_c
                sx, sy = 1.0, 1.0
            elif self._drag_mode == "tl":
                ax, ay = sr.right(), sr.bottom()
                rx, ry = sr.left() + dx_c, sr.top() + dy_c
                sx, sy = -1.0, -1.0
            elif self._drag_mode == "tr":
                ax, ay = sr.left(), sr.bottom()
                rx, ry = sr.right() + dx_c, sr.top() + dy_c
                sx, sy = 1.0, -1.0
            else:  # "bl"
                ax, ay = sr.right(), sr.top()
                rx, ry = sr.left() + dx_c, sr.bottom() + dy_c
                sx, sy = -1.0, 1.0

            raw_w = max(min_dim, (rx - ax) * sx)
            raw_h = max(min_dim, (ry - ay) * sy)

            keep_aspect = not bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if self._image_natural_size is not None and self._image_natural_size[1] > 0:
                aspect = self._image_natural_size[0] / self._image_natural_size[1]
            else:
                aspect = sr.width() / max(1.0, sr.height())

            if keep_aspect:
                if raw_w / aspect >= raw_h:
                    new_w = raw_w
                    new_h = new_w / aspect
                else:
                    new_h = raw_h
                    new_w = new_h * aspect

                min_w = max(min_dim, min_dim * aspect)
                if new_w < min_w:
                    new_w = min_w
                    new_h = new_w / aspect
            else:
                new_w = raw_w
                new_h = raw_h

            edge_x = ax + sx * new_w
            edge_y = ay + sy * new_h
            snap_dx, target_x = self._snap_axis_points((edge_x,), targets_x, tol_x)
            snap_dy, target_y = self._snap_axis_points((edge_y,), targets_y, tol_y)

            if keep_aspect:
                use_x = (
                    snap_dx is not None
                    and (target_x - ax) * sx >= min_dim
                    and (snap_dy is None or abs(snap_dx) / tol_x <= abs(snap_dy) / tol_y)
                )
                use_y = (
                    not use_x
                    and snap_dy is not None
                    and (target_y - ay) * sy >= min_dim
                )
                if use_x:
                    cand_w = (target_x - ax) * sx
                    cand_h = cand_w / aspect
                    if cand_h >= min_dim:
                        new_w, new_h = cand_w, cand_h
                elif use_y:
                    cand_h = (target_y - ay) * sy
                    cand_w = cand_h * aspect
                    if cand_w >= min_dim:
                        new_w, new_h = cand_w, cand_h
            else:
                if snap_dx is not None and (target_x - ax) * sx >= min_dim:
                    new_w = (target_x - ax) * sx
                if snap_dy is not None and (target_y - ay) * sy >= min_dim:
                    new_h = (target_y - ay) * sy

            draw_w = max(1, round(new_w))
            draw_h = max(1, round(new_h))
            new_left = ax if sx > 0 else ax - draw_w
            new_top = ay if sy > 0 else ay - draw_h

            _, _, base_x, base_y = self._apply_clip_canvas_rect(
                new_left, new_top, draw_w, draw_h, save_size=True
            )

            rendered_left = base_x + round(self.current_clip.x)
            rendered_top = base_y + round(self.current_clip.y)
            rendered_edge_x = rendered_left + draw_w if sx > 0 else rendered_left
            rendered_edge_y = rendered_top + draw_h if sy > 0 else rendered_top

            self._active_guides_x = self._collect_matching_guides((rendered_edge_x,), targets_x)
            self._active_guides_y = self._collect_matching_guides((rendered_edge_y,), targets_y)

            self.show_frame(
                self.current_clip.source,
                0,
                self.current_clip
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False
            self._drag_mode = None
            self.drag_start = None
            self.clip_start = None
            self._start_canvas_rect = None
            self._active_guides_x = []
            self._active_guides_y = []
            self.update()

        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
            super().paintEvent(event)

            if not self._selected or self.current_clip is None:
                return

            img_rect = self._get_image_widget_rect()
            if img_rect is None:
                return

            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipRect(self.contentsRect())

            pm_rect = self._get_pixmap_rect()
            if pm_rect is not None and self.dragging:
                guide_pen = QPen(QColor("#22d3ee"), 1.0, Qt.PenStyle.DashLine)
                guide_pen.setCosmetic(True)
                painter.setPen(guide_pen)
                canvas_w, canvas_h = self._get_canvas_size()
                sx = pm_rect.width() / float(canvas_w)
                sy = pm_rect.height() / float(canvas_h)

                for gx in self._active_guides_x:
                    wx = pm_rect.x() + gx * sx
                    painter.drawLine(
                        QPointF(wx, pm_rect.top()),
                        QPointF(wx, pm_rect.bottom())
                    )

                for gy in self._active_guides_y:
                    wy = pm_rect.y() + gy * sy
                    painter.drawLine(
                        QPointF(pm_rect.left(), wy),
                        QPointF(pm_rect.right(), wy)
                    )

            pen = QPen(QColor("#8b5cf6"), 1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(img_rect)

            handle_size = 10.0
            half = handle_size / 2.0
            painter.setPen(QPen(QColor("#8b5cf6"), 1.5))
            painter.setBrush(QBrush(QColor("#ffffff")))

            for pt in (
                img_rect.topLeft(),
                img_rect.topRight(),
                img_rect.bottomLeft(),
                img_rect.bottomRight(),
            ):
                painter.drawRect(
                    QRectF(pt.x() - half, pt.y() - half, handle_size, handle_size)
                )


    def _get_pixmap_rect(self):
        pixmap = self.pixmap()

        if (
            pixmap is None
            or pixmap.isNull()
            or pixmap.width() <= 0
            or pixmap.height() <= 0
        ):
            return None

        cr = self.contentsRect()

        pm_w = float(pixmap.width())
        pm_h = float(pixmap.height())

        pm_x = cr.x() + (cr.width() - pm_w) / 2.0
        pm_y = cr.y() + (cr.height() - pm_h) / 2.0

        return QRectF(pm_x, pm_y, pm_w, pm_h)


    def _get_image_widget_rect(self):
        if self._image_canvas_rect is None:
            return None

        pm_rect = self._get_pixmap_rect()

        if pm_rect is None:
            return None

        canvas_w, canvas_h = self._get_canvas_size()
        scale_x = pm_rect.width() / float(canvas_w)
        scale_y = pm_rect.height() / float(canvas_h)

        return QRectF(
            pm_rect.x() + self._image_canvas_rect.x() * scale_x,
            pm_rect.y() + self._image_canvas_rect.y() * scale_y,
            self._image_canvas_rect.width() * scale_x,
            self._image_canvas_rect.height() * scale_y,
        )


    def _hit_test_corner(self, pos, img_rect: QRectF, radius: float = 10.0):
            corners = {
                "tl": img_rect.topLeft(),
                "tr": img_rect.topRight(),
                "bl": img_rect.bottomLeft(),
                "br": img_rect.bottomRight(),
            }
            best_key = None
            best_dist_sq = radius * radius
            for key, pt in corners.items():
                dx = pos.x() - pt.x()
                dy = pos.y() - pt.y()
                dist_sq = dx * dx + dy * dy
                if dist_sq <= best_dist_sq:
                    best_dist_sq = dist_sq
                    best_key = key
            return best_key


    def _snap_axis_points(self, points, targets, tolerance: float):
            best_delta = None
            best_abs = tolerance
            best_target = None

            for p in points:
                for t in targets:
                    diff = t - p
                    adiff = abs(diff)
                    if adiff <= best_abs:
                        best_abs = adiff
                        best_delta = diff
                        best_target = t

            return best_delta, best_target

    def _collect_matching_guides(self, points, targets, eps: float = 0.5):
            guides = []
            for t in targets:
                if any(abs(p - t) <= eps for p in points):
                    guides.append(t)
            return guides

    def _get_snap_targets(self):
        canvas_w, canvas_h = self._get_canvas_size()
        return (
            (0.0, canvas_w / 2.0, float(canvas_w)),
            (0.0, canvas_h / 2.0, float(canvas_h)),
        )
    
    def _apply_clip_canvas_rect(self, left: float, top: float, w: float, h: float, save_size: bool):
        canvas_w, canvas_h = self._get_canvas_size()
        draw_w = max(1, round(w))
        draw_h = max(1, round(h))

        if save_size:
            self.current_clip.width = float(draw_w)
            self.current_clip.height = float(draw_h)

        base_x = (canvas_w - draw_w) // 2
        base_y = (canvas_h - draw_h) // 2
        self.current_clip.x = left - base_x
        self.current_clip.y = top - base_y
        return draw_w, draw_h, base_x, base_y
    def show_frame(self, path: str, time: float, clip=None):
        if clip is None or clip is not self.current_clip:
            self._selected = False
            self._drag_mode = None
            self.dragging = False
            self._start_canvas_rect = None
            self._active_guides_x = []
            self._active_guides_y = []
            self._video_frame = None

        self.current_clip = clip

        if is_image_file(path):
            self._video_frame = None

            if self._cap is not None:
                self._cap.release()
                self._cap = None
                self._cap_path = None

            if self.engine is None:
                self._image_canvas_rect = None
                self._image_natural_size = None
                return

            width, height = self._get_canvas_size()

            frame = self.engine.frame_create(width, height)
            image = self.engine.image_load(os.fsencode(path))

            if not frame or not image:
                self._image_canvas_rect = None
                self._image_natural_size = None
                if frame:
                    self.engine.frame_destroy(frame)
                if image:
                    self.engine.image_destroy(image)
                return

            try:
                self.engine.frame_fill(frame, 0, 0, 0, 255)

                image_width = image.contents.width
                image_height = image.contents.height
                if image_width <= 0 or image_height <= 0:
                    self._image_canvas_rect = None
                    self._image_natural_size = None
                    return

                _, _, x, y, draw_width, draw_height = self._compute_clip_rect(
                    image_width, image_height
                )

                self.engine.image_draw_scaled(
                    frame,
                    image,
                    x,
                    y,
                    draw_width,
                    draw_height
                )

                self.show_engine_frame(frame)

            finally:
                self.engine.image_destroy(image)
                self.engine.frame_destroy(frame)

            return

        if self._video_frame is not None:
            self._render_video_qimage(self._video_frame)
            return

        cap = self._get_cap(path)
        if cap is None or not cap.isOpened():
            self._image_canvas_rect = None
            self._image_natural_size = None
            return

        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, time) * 1000.0)
        ret, frame_bgr = cap.read()
        if (not ret or frame_bgr is None) and time > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame_bgr = cap.read()

        if not ret or frame_bgr is None:
            self._image_canvas_rect = None
            self._image_natural_size = None
            return

        frame_rgba = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGBA)
        h, w, _ = frame_rgba.shape
        qimg = QImage(
            frame_rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888
        ).copy()
        self._video_frame = qimg
        self._render_video_qimage(qimg)

# ============================================================
# VIDEO EXPORT
# ============================================================


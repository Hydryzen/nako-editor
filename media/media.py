from effects.preview import EffectCache
from runtime_paths import ffprobe_path
import math
import subprocess
import shutil
import os
from pathlib import Path
import cv2
import ctypes
from PySide6.QtCore import (
    Qt,
    QObject,
    QRunnable,
    QThreadPool,
    Signal
)
from PySide6.QtGui import  QImage, QPixmap

from PySide6.QtWidgets import (
    QLabel,
    QSizePolicy,
    QMenu
)

from PySide6.QtCore import QRectF, QPointF

from PySide6.QtGui import QPainter, QPainterPath, QPen, QBrush, QColor, QPolygonF, QFont
from project.history import recorded
# ============================================================
# THUMBNAIL CACHE
# ============================================================

_thumb_cache = {}
_thumb_pending = set()
_thumb_pool = QThreadPool.globalInstance()

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"
}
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
                ffprobe_path(),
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

        # 1. Manejo explícito de imágenes estáticas
        if is_image_file(path):
            img = QImage(path)
            if img.isNull():
                self.signals.ready.emit(self.key, QImage())
                return
            img = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            self.signals.ready.emit(self.key, img)
            return

        # 2. PROTECCIÓN TOTAL PARA VIDEO/AUDIO
        cap = None
        try:
            # MOVER VideoCapture DENTRO del try
            cap = cv2.VideoCapture(path)

            # Validación crítica: ¿Se abrió realmente como video?
            if not cap.isOpened():
                # Es probable que sea solo audio o formato no soportado por CV2
                self.signals.ready.emit(self.key, QImage())
                return

            # Validación de FPS para evitar "divide by zero" lógico
            fps = cap.get(cv2.CAP_PROP_FPS)
            if fps <= 0:
                # Archivo abierto pero sin stream de video válido (ej. MP3)
                cap.release()
                self.signals.ready.emit(self.key, QImage())
                return

            # Ahora es seguro hacer seek
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, time_sec) * 1000)

            ok, frame = cap.read()

            if not ok or frame is None:
                self.signals.ready.emit(self.key, QImage())
                return

            # Conversión a QImage
            frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            fh, fw, ch = frame.shape
            
            img = QImage(frame.data, fw, fh, ch * fw, QImage.Format.Format_RGB888).copy()
            img = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            
            self.signals.ready.emit(self.key, img)

        except Exception as e:
            # Captura CUALQUIER error (incluido el divide by zero de C++)
            # Esto evita que el hilo mate la aplicación
            print(f"[WARN] ThumbnailWorker error en {path}: {e}")
            self.signals.ready.emit(self.key, QImage())
        
        finally:
            if cap is not None and cap.isOpened():
                cap.release()

def get_thumb(path: str, time_sec: float, w=160, h=90) -> QPixmap:
    key = (path, round(time_sec, 1), w, h)

    if os.path.splitext(path)[1].lower() in AUDIO_EXTENSIONS:
        return QPixmap()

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
        self.history = None
        self.current_clip = None
        self._active_clips = []
        self._layer_rects = {}
        self._layer_natural_sizes = {}
        self._layer_images = {}
        self.dragging = False
        self.drag_start = None
        self.clip_start = None
        self._selected = False
        self._image_canvas_rect = None
        self._drag_mode = None
        self._start_canvas_rect = None
        self._start_rotation = 0.0
        self._rot_center_widget = None
        self._rot_start_pointer_angle = 0.0
        self._rot_start_clip_angle = 0.0
        self._image_natural_size = None
        self._snap_tolerance_px = 8.0
        self._active_guides_x = []
        self._active_guides_y = []

        self.setMouseTracking(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.setMinimumSize(240, 135)

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        style_path = Path(__file__).with_name("media.qss")
        self.setStyleSheet(style_path.read_text(encoding="utf-8"))

        self._cap = None
        self._cap_path = None
        self._video_frame = None
        self._video_frames = {}
        self._image_cache = {}   # ruta -> (versión del archivo, QImage)
        self._fx_cache = EffectCache()
        self._timeline_time = 0.0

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
        self._canvas = img
        pix = QPixmap.fromImage(img)
        self.setPixmap(
            pix.scaled(
                max(1, self.width() - 8),
                max(1, self.height() - 8),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

    def resizeEvent(self, event):
        """El último fotograma se reajusta al cambiar el tamaño del reproductor."""
        super().resizeEvent(event)
        if getattr(self, "_canvas", None) is not None:
            self._display_canvas_image(self._canvas)

    @staticmethod
    def _clip_key(clip):
        clip_id = getattr(clip, "id", None)
        return clip_id if clip_id is not None else id(clip)

    def _compute_clip_rect_for(self, clip, media_width: int, media_height: int):
        width, height = self._get_canvas_size()

        if (
            clip is not None
            and clip.width is not None
            and clip.height is not None
            and clip.width > 0
            and clip.height > 0
        ):
            draw_width = max(1, round(clip.width))
            draw_height = max(1, round(clip.height))
        else:
            scale = min(
                width / media_width,
                height / media_height
            )
            draw_width = max(1, int(media_width * scale))
            draw_height = max(1, int(media_height * scale))

        x = (width - draw_width) // 2
        y = (height - draw_height) // 2
        if clip is not None:
            x += round(clip.x)
            y += round(clip.y)

        return width, height, x, y, draw_width, draw_height

    def _compute_clip_rect(self, media_width: int, media_height: int):
        width, height, x, y, draw_width, draw_height = self._compute_clip_rect_for(
            self.current_clip,
            media_width,
            media_height,
        )
        self._image_natural_size = (media_width, media_height)
        self._image_canvas_rect = QRectF(x, y, draw_width, draw_height)
        return width, height, x, y, draw_width, draw_height

    def clear_frame(self):
        self.current_clip = None
        self._active_clips = []
        self._layer_rects = {}
        self._layer_natural_sizes = {}
        self._layer_images = {}
        self._selected = False
        self._drag_mode = None
        self.dragging = False
        self._start_canvas_rect = None
        self._active_guides_x = []
        self._active_guides_y = []
        self._image_canvas_rect = None
        self._image_natural_size = None
        self._video_frame = None
        self._video_frames = {}
        self._image_cache = {}
        self._fx_cache.clear()
        self._canvas = None
        self.clear()
        self.update()

    def _load_image_qimage(self, path: str):
        if self.engine is not None:
            image = self.engine.image_load(os.fsencode(path))
            if not image:
                return None
            try:
                image_width = image.contents.width
                image_height = image.contents.height
                if image_width <= 0 or image_height <= 0:
                    return None
                data = ctypes.string_at(
                    image.contents.pixels,
                    image.contents.stride * image_height,
                )
                return QImage(
                    data,
                    image_width,
                    image_height,
                    image.contents.stride,
                    QImage.Format.Format_RGBA8888,
                ).copy()
            finally:
                self.engine.image_destroy(image)

        qimg = QImage(path)
        if qimg.isNull():
            return None
        if qimg.format() != QImage.Format.Format_RGBA8888:
            qimg = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
        return qimg

    def _layer_image(self, path: str):
        """Imagen fija ya decodificada; se relee solo si el archivo cambia."""
        try:
            stat = os.stat(path)
        except OSError:
            return None
        version = (stat.st_mtime_ns, stat.st_size)
        cached = self._image_cache.get(path)
        if cached is None or cached[0] != version:
            cached = self._image_cache[path] = (version, self._load_image_qimage(path))
        return cached[1]

    def _sync_selected_layer_state(self):
        if self.current_clip is None:
            self._image_canvas_rect = None
            self._image_natural_size = None
            return
        key = self._clip_key(self.current_clip)
        rect = self._layer_rects.get(key)
        self._image_canvas_rect = QRectF(rect) if rect is not None else None
        self._image_natural_size = self._layer_natural_sizes.get(key)

    def _decode_video_frame(self, path: str, time_sec: float):
        cap = self._get_cap(path)
        if cap is None or not cap.isOpened():
            return None

        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, time_sec) * 1000.0)
        ret, frame_bgr = cap.read()
        if (not ret or frame_bgr is None) and time_sec > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame_bgr = cap.read()

        if not ret or frame_bgr is None:
            return None

        frame_rgba = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGBA)
        h, w, _ = frame_rgba.shape
        return QImage(
            frame_rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888
        ).copy()

    @staticmethod
    def _transition_mask(mask, width, height):
        path = QPainterPath()
        if mask[0] == "rect":
            _, x0, y0, x1, y1 = mask
            path.addRect(QRectF(x0 * width, y0 * height, (x1 - x0) * width, (y1 - y0) * height))
            return path
        _, fraction, inside = mask
        radius = fraction * math.hypot(width, height) / 2.0
        path.addEllipse(QPointF(width / 2.0, height / 2.0), radius, radius)
        if inside:
            return path
        full = QPainterPath()
        full.addRect(QRectF(0, 0, width, height))
        return full.subtracted(path)

    def _render_image_layers(self):
        width, height = self._get_canvas_size()
        canvas = QImage(width, height, QImage.Format.Format_RGBA8888)
        canvas.fill(QColor(0, 0, 0, 255))

        self._layer_rects = {}
        self._layer_natural_sizes = {}
        self._layer_images = {}

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        for clip in self._active_clips:
            key = self._clip_key(clip)
            if is_image_file(clip.source):
                qimage = self._layer_image(clip.source)
            else:
                qimage = self._video_frames.get(key)
            if qimage is None or qimage.isNull():
                continue

            media_w = qimage.width()
            media_h = qimage.height()
            if media_w <= 0 or media_h <= 0:
                continue

            _, _, x, y, draw_width, draw_height = self._compute_clip_rect_for(
                clip,
                media_w,
                media_h,
            )

            self._layer_rects[key] = QRectF(x, y, draw_width, draw_height)
            self._layer_natural_sizes[key] = (media_w, media_h)
            self._layer_images[key] = qimage

            angle = float(getattr(clip, "rotation", 0.0) or 0.0)
            raw_opacity = getattr(clip, "opacity", 1.0)
            opacity = (
                1.0
                if raw_opacity is None
                else max(0.0, min(1.0, float(raw_opacity)))
            )
            effect = (getattr(self, "_layer_effects", None) or {}).get(key)
            if effect:
                opacity *= max(0.0, min(1.0, effect["opacity"]))

            painter.save()
            painter.setOpacity(opacity)
            if effect:
                if effect["mask"]:
                    painter.setClipPath(self._transition_mask(effect["mask"], width, height))
                painter.translate(effect["dx"] * width, effect["dy"] * height)
            white = effect["white"] if effect else 0.0
            if abs(angle) >= 1e-6:
                cx = x + draw_width / 2.0
                cy = y + draw_height / 2.0
                painter.translate(cx, cy)
                painter.rotate(angle)
                target = QRectF(-draw_width / 2.0, -draw_height / 2.0, draw_width, draw_height)
            else:
                target = QRectF(x, y, draw_width, draw_height)
            painter.drawImage(
                target,
                self._fx_cache.apply(
                    key,
                    qimage,
                    getattr(clip, "effects", None),
                    (draw_width, draw_height),
                    self._timeline_time,
                ),
            )
            if white > 0.0:
                painter.fillRect(target, QColor(255, 255, 255, round(min(1.0, white) * 255)))
            painter.restore()

        painter.end()

        self._fx_cache.retain(self._layer_rects)
        # Solo se conservan las imágenes en pantalla, para no acumular memoria.
        used = {clip.source for clip in self._active_clips}
        self._image_cache = {p: v for p, v in self._image_cache.items() if p in used}
        self._sync_selected_layer_state()
        self._display_canvas_image(canvas)

    def refresh_effects(self):
        """Redibuja los fotogramas ya decodificados tras cambiar un efecto."""
        if self._active_clips:
            self._render_image_layers()
            self.update()

    def _sync_active_clips_selection(self, new_clips):
        self._active_clips = new_clips

        if self.current_clip is not None:
            cur_id = getattr(self.current_clip, "id", None)
            matched = next(
                (
                    c for c in new_clips
                    if c is self.current_clip
                    or (cur_id is not None and getattr(c, "id", None) == cur_id)
                ),
                None,
            )
            if matched is not None:
                self.current_clip = matched
            else:
                self.current_clip = None
                self._selected = False
                self._drag_mode = None
                self.dragging = False
                self._start_canvas_rect = None
                self._active_guides_x = []
                self._active_guides_y = []

    def show_layers(self, clips, video_frames=None, decode_times=None, layer_effects=None, timeline_time=0.0):
        new_clips = list(clips or [])
        active_keys = {self._clip_key(c) for c in new_clips}

        self._video_frames = {
            k: v for k, v in self._video_frames.items()
            if k in active_keys
        }

        provided_keys = set()
        if video_frames:
            for k, qimg in video_frames.items():
                if k in active_keys and qimg is not None and not qimg.isNull():
                    if qimg.format() != QImage.Format.Format_RGBA8888:
                        qimg = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
                    self._video_frames[k] = qimg
                    provided_keys.add(k)

        if decode_times:
            for clip in new_clips:
                if is_image_file(clip.source):
                    continue
                key = self._clip_key(clip)
                if key in decode_times and key not in provided_keys:
                    decoded = self._decode_video_frame(clip.source, decode_times[key])
                    if decoded is not None and not decoded.isNull():
                        self._video_frames[key] = decoded

        self._video_frame = next(
            (
                self._video_frames[self._clip_key(c)]
                for c in new_clips
                if not is_image_file(c.source)
                and self._clip_key(c) in self._video_frames
            ),
            None,
        )

        if all(is_image_file(c.source) for c in new_clips):
            if self._cap is not None:
                self._cap.release()
                self._cap = None
                self._cap_path = None

        self._layer_effects = dict(layer_effects) if layer_effects else {}
        self._sync_active_clips_selection(new_clips)
        self._timeline_time = float(timeline_time)
        self._render_image_layers()
        self.update()

    def show_image_layers(self, clips):
        self.show_layers(clips)

    def _render_qimage_on_canvas(self, qimage: QImage):
        if qimage is None or qimage.isNull():
            return

        media_w = qimage.width()
        media_h = qimage.height()
        if media_w <= 0 or media_h <= 0:
            self._image_canvas_rect = None
            self._image_natural_size = None
            return

        width, height, x, y, draw_width, draw_height = self._compute_clip_rect(
            media_w, media_h
        )

        angle = (
            float(getattr(self.current_clip, "rotation", 0.0) or 0.0)
            if self.current_clip is not None
            else 0.0
        )
        raw_opacity = (
            getattr(self.current_clip, "opacity", 1.0)
            if self.current_clip is not None
            else 1.0
        )
        opacity = (
            1.0
            if raw_opacity is None
            else max(0.0, min(1.0, float(raw_opacity)))
        )

        canvas = QImage(width, height, QImage.Format.Format_RGBA8888)
        canvas.fill(QColor(0, 0, 0, 255))

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(opacity)
        if abs(angle) >= 1e-6:
            cx = x + draw_width / 2.0
            cy = y + draw_height / 2.0
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(angle)
            painter.drawImage(
                QRectF(-draw_width / 2.0, -draw_height / 2.0, draw_width, draw_height),
                qimage,
            )
            painter.restore()
        else:
            painter.drawImage(QRectF(x, y, draw_width, draw_height), qimage)
        painter.end()

        self._display_canvas_image(canvas)

    def show_video_frame(self, qimage: QImage, clip=None, active_clips=None):
        if active_clips and clip is not None:
            key = self._clip_key(clip)
            self.show_layers(active_clips, video_frames={key: qimage})
            return

        self._active_clips = []
        self._layer_rects = {}
        self._layer_natural_sizes = {}
        self._layer_images = {}
        self._video_frames = {}
        if clip is None or clip is not self.current_clip:
            self._selected = False
            self._drag_mode = None
            self.dragging = False
            self._start_canvas_rect = None
            self._active_guides_x = []
            self._active_guides_y = []

        self.current_clip = clip
        self._video_frame = qimage
        self._render_qimage_on_canvas(qimage)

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

    _HANDLE_LOCAL_SIGNS = {
        "tl": (-1.0, -1.0),
        "tc": (0.0, -1.0),
        "tr": (1.0, -1.0),
        "rc": (1.0, 0.0),
        "br": (1.0, 1.0),
        "bc": (0.0, 1.0),
        "bl": (-1.0, 1.0),
        "lc": (-1.0, 0.0),
    }

    _HANDLE_BASE_ANGLES = {
        "lc": 0.0,
        "rc": 0.0,
        "tl": 45.0,
        "br": 45.0,
        "tc": 90.0,
        "bc": 90.0,
        "tr": 135.0,
        "bl": 135.0,
    }

    def _get_clip_rotation(self) -> float:
        if self.current_clip is None:
            return 0.0
        return float(getattr(self.current_clip, "rotation", 0.0) or 0.0)

    def _canvas_to_widget(self, pt: QPointF):
        pm_rect = self._get_pixmap_rect()
        if pm_rect is None:
            return None
        canvas_w, canvas_h = self._get_canvas_size()
        sx = pm_rect.width() / float(canvas_w)
        sy = pm_rect.height() / float(canvas_h)
        return QPointF(pm_rect.x() + pt.x() * sx, pm_rect.y() + pt.y() * sy)

    def _widget_to_canvas(self, pt: QPointF):
        pm_rect = self._get_pixmap_rect()
        if pm_rect is None:
            return None
        canvas_w, canvas_h = self._get_canvas_size()
        sx = float(canvas_w) / pm_rect.width()
        sy = float(canvas_h) / pm_rect.height()
        return QPointF((pt.x() - pm_rect.x()) * sx, (pt.y() - pm_rect.y()) * sy)

    @staticmethod
    def _local_to_canvas(lx: float, ly: float, center: QPointF, angle_deg: float) -> QPointF:
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        return QPointF(
            center.x() + lx * cos_a - ly * sin_a,
            center.y() + lx * sin_a + ly * cos_a,
        )

    @staticmethod
    def _canvas_to_local(pt: QPointF, center: QPointF, angle_deg: float) -> QPointF:
        dx = pt.x() - center.x()
        dy = pt.y() - center.y()
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        return QPointF(
            dx * cos_a + dy * sin_a,
            -dx * sin_a + dy * cos_a,
        )

    def _get_handles_widget(self):
        if self._image_canvas_rect is None:
            return None
        pm_rect = self._get_pixmap_rect()
        if pm_rect is None:
            return None

        rect = self._image_canvas_rect
        center_c = rect.center()
        half_w = rect.width() / 2.0
        half_h = rect.height() / 2.0
        angle = self._get_clip_rotation()

        handles = {}
        for key, (sx, sy) in self._HANDLE_LOCAL_SIGNS.items():
            c_pt = self._local_to_canvas(sx * half_w, sy * half_h, center_c, angle)
            w_pt = self._canvas_to_widget(c_pt)
            if w_pt is None:
                return None
            handles[key] = w_pt

        center_w = self._canvas_to_widget(center_c)
        tc_w = handles["tc"]
        dx = tc_w.x() - center_w.x()
        dy = tc_w.y() - center_w.y()
        length = math.hypot(dx, dy)
        if length > 1e-6:
            nx, ny = dx / length, dy / length
        else:
            rad = math.radians(angle)
            nx, ny = math.sin(rad), -math.cos(rad)

        handles["rot"] = QPointF(tc_w.x() + nx * 26.0, tc_w.y() + ny * 26.0)
        return handles

    def _point_in_clip(self, pos_widget: QPointF) -> bool:
        if self._image_canvas_rect is None:
            return False
        pt_c = self._widget_to_canvas(pos_widget)
        if pt_c is None:
            return False
        local = self._canvas_to_local(
            pt_c, self._image_canvas_rect.center(), self._get_clip_rotation()
        )
        return (
            abs(local.x()) <= self._image_canvas_rect.width() / 2.0
            and abs(local.y()) <= self._image_canvas_rect.height() / 2.0
        )

    def _point_in_layer(self, clip, pos_widget: QPointF) -> bool:
        if clip is None:
            return False
        key = self._clip_key(clip)
        rect = self._layer_rects.get(key)
        if rect is None or rect.width() <= 0 or rect.height() <= 0:
            return False

        pt_c = self._widget_to_canvas(pos_widget)
        if pt_c is None:
            return False

        angle = float(getattr(clip, "rotation", 0.0) or 0.0)
        local = self._canvas_to_local(pt_c, rect.center(), angle)
        half_w = rect.width() / 2.0
        half_h = rect.height() / 2.0
        if abs(local.x()) > half_w or abs(local.y()) > half_h:
            return False

        qimg = self._layer_images.get(key)
        if qimg is None or qimg.isNull() or qimg.width() <= 0 or qimg.height() <= 0:
            return True

        u = (local.x() + half_w) / rect.width()
        v = (local.y() + half_h) / rect.height()
        px = max(0, min(qimg.width() - 1, int(u * qimg.width())))
        py = max(0, min(qimg.height() - 1, int(v * qimg.height())))
        return qimg.pixelColor(px, py).alpha() > 16

    def _find_layer_at(self, pos_widget: QPointF):
        for clip in reversed(self._active_clips):
            if self._point_in_layer(clip, pos_widget):
                return clip
        return None

    def _refresh_after_transform(self):
        if self._active_clips:
            self._render_image_layers()
            self.update()
        elif self.current_clip is not None:
            self.show_frame(self.current_clip.source, 0, self.current_clip)

    def _hit_test_handle(self, pos: QPointF, handles: dict, radius: float = 10.0):
        if not handles:
            return None

        rot_pt = handles.get("rot")
        if rot_pt is not None:
            dx = pos.x() - rot_pt.x()
            dy = pos.y() - rot_pt.y()
            if dx * dx + dy * dy <= (radius + 2.0) ** 2:
                return "rot"

        best_key = None
        best_dist_sq = radius * radius
        for key in self._HANDLE_LOCAL_SIGNS:
            pt = handles[key]
            dx = pos.x() - pt.x()
            dy = pos.y() - pt.y()
            dist_sq = dx * dx + dy * dy
            if dist_sq <= best_dist_sq:
                best_dist_sq = dist_sq
                best_key = key
        return best_key

    def _cursor_for_handle(self, handle_key: str):
        if handle_key == "rot":
            return Qt.CursorShape.PointingHandCursor
        base = self._HANDLE_BASE_ANGLES.get(handle_key)
        if base is None:
            return Qt.CursorShape.ArrowCursor
        eff = (base + self._get_clip_rotation()) % 180.0
        if eff < 22.5 or eff >= 157.5:
            return Qt.CursorShape.SizeHorCursor
        if eff < 67.5:
            return Qt.CursorShape.SizeFDiagCursor
        if eff < 112.5:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.SizeBDiagCursor

    @recorded("Restablecer rotación")
    def _reset_clip_rotation(self):
        if self.current_clip is None:
            return
        self.current_clip.rotation = 0.0
        self._refresh_after_transform()

    def mouseDoubleClickEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.current_clip is not None
            and self._selected
        ):
            handles = self._get_handles_widget()
            if self._hit_test_handle(event.position(), handles) == "rot":
                self._reset_clip_rotation()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        pos = QPointF(event.pos())
        if self._active_clips:
            target_clip = None
            if self._selected and self.current_clip is not None:
                handles = self._get_handles_widget()
                if (
                    self._hit_test_handle(pos, handles) is not None
                    or self._point_in_layer(self.current_clip, pos)
                ):
                    target_clip = self.current_clip

            if target_clip is None:
                target_clip = self._find_layer_at(pos)

            if target_clip is not None:
                self.current_clip = target_clip
                self._sync_selected_layer_state()
                self._selected = True
                self.update()
                menu = QMenu(self)
                if self.history is not None:
                    self.history.add_menu_actions(menu)
                    menu.addSeparator()
                reset_action = menu.addAction("Restablecer rotación (0°)")
                reset_action.setEnabled(abs(self._get_clip_rotation()) >= 1e-6)
                chosen = menu.exec(event.globalPos())
                if chosen == reset_action:
                    self._reset_clip_rotation()
                event.accept()
                return
        elif (
            self.current_clip is not None
            and (self._selected or self._point_in_clip(pos))
        ):
            self._selected = True
            self.update()
            menu = QMenu(self)
            if self.history is not None:
                self.history.add_menu_actions(menu)
                menu.addSeparator()
            reset_action = menu.addAction("Restablecer rotación (0°)")
            reset_action.setEnabled(abs(self._get_clip_rotation()) >= 1e-6)
            chosen = menu.exec(event.globalPos())
            if chosen == reset_action:
                self._reset_clip_rotation()
            event.accept()
            return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event):
        # Mover, escalar o rotar en el preview es una sola operación.
        if self.history is not None and event.button() == Qt.MouseButton.LeftButton:
            self.history.begin_interaction()
        self._handle_mouse_press(event)

    def mouseReleaseEvent(self, event):
        self._handle_mouse_release(event)
        if self.history is not None and event.button() == Qt.MouseButton.LeftButton:
            self.history.end_interaction()

    def _handle_mouse_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._active_clips:
            handles = (
                self._get_handles_widget()
                if (self._selected and self.current_clip is not None)
                else None
            )
            hit = self._hit_test_handle(event.position(), handles) if handles else None

            if hit == "rot" and self._image_canvas_rect is not None:
                center_w = self._canvas_to_widget(self._image_canvas_rect.center())
                if center_w is not None:
                    self._drag_mode = "rot"
                    self.dragging = True
                    self.drag_start = event.position()
                    self._rot_center_widget = center_w
                    self._rot_start_pointer_angle = math.degrees(
                        math.atan2(
                            event.position().y() - center_w.y(),
                            event.position().x() - center_w.x(),
                        )
                    )
                    self._rot_start_clip_angle = self._get_clip_rotation()
                    self._start_canvas_rect = QRectF(self._image_canvas_rect)
                    self._start_rotation = self._rot_start_clip_angle
            elif hit is not None and self._image_canvas_rect is not None:
                self._drag_mode = hit
                self.dragging = True
                self.drag_start = event.position()
                self.clip_start = (
                    self.current_clip.x,
                    self.current_clip.y,
                )
                self._start_canvas_rect = QRectF(self._image_canvas_rect)
                self._start_rotation = self._get_clip_rotation()
            else:
                hit_clip = self._find_layer_at(event.position())
                if hit_clip is not None:
                    self.current_clip = hit_clip
                    self._sync_selected_layer_state()
                    if self._image_canvas_rect is not None:
                        self._selected = True
                        self._drag_mode = "move"
                        self.dragging = True
                        self.drag_start = event.position()
                        self.clip_start = (
                            self.current_clip.x,
                            self.current_clip.y,
                        )
                        self._start_canvas_rect = QRectF(self._image_canvas_rect)
                        self._start_rotation = self._get_clip_rotation()
                        self._active_guides_x = []
                        self._active_guides_y = []
                else:
                    self._selected = False
                    self.current_clip = None
                    self._drag_mode = None
                    self.dragging = False
                    self._start_canvas_rect = None
                    self._image_canvas_rect = None
                    self._image_natural_size = None
                    self._active_guides_x = []
                    self._active_guides_y = []

            self.update()
            super().mousePressEvent(event)
            return

        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.current_clip is not None
        ):
            handles = self._get_handles_widget() if self._selected else None
            hit = self._hit_test_handle(event.position(), handles) if handles else None

            if hit == "rot" and self._image_canvas_rect is not None:
                center_w = self._canvas_to_widget(self._image_canvas_rect.center())
                if center_w is not None:
                    self._drag_mode = "rot"
                    self.dragging = True
                    self.drag_start = event.position()
                    self._rot_center_widget = center_w
                    self._rot_start_pointer_angle = math.degrees(
                        math.atan2(
                            event.position().y() - center_w.y(),
                            event.position().x() - center_w.x(),
                        )
                    )
                    self._rot_start_clip_angle = self._get_clip_rotation()
                    self._start_canvas_rect = QRectF(self._image_canvas_rect)
                    self._start_rotation = self._rot_start_clip_angle
            elif hit is not None and self._image_canvas_rect is not None:
                self._drag_mode = hit
                self.dragging = True
                self.drag_start = event.position()
                self.clip_start = (
                    self.current_clip.x,
                    self.current_clip.y,
                )
                self._start_canvas_rect = QRectF(self._image_canvas_rect)
                self._start_rotation = self._get_clip_rotation()
            elif self._point_in_clip(event.position()) and self._image_canvas_rect is not None:
                self._selected = True
                self._drag_mode = "move"
                self.dragging = True
                self.drag_start = event.position()
                self.clip_start = (
                    self.current_clip.x,
                    self.current_clip.y,
                )
                self._start_canvas_rect = QRectF(self._image_canvas_rect)
                self._start_rotation = self._get_clip_rotation()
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
            if self._active_clips:
                if self._selected and self.current_clip is not None:
                    handles = self._get_handles_widget()
                    hit = self._hit_test_handle(event.position(), handles)
                    if hit is not None:
                        self.setCursor(self._cursor_for_handle(hit))
                    elif self._find_layer_at(event.position()) is not None:
                        self.setCursor(Qt.CursorShape.SizeAllCursor)
                    else:
                        self.setCursor(Qt.CursorShape.ArrowCursor)
                elif self._find_layer_at(event.position()) is not None:
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)

                super().mouseMoveEvent(event)
                return

            if self._selected and self.current_clip is not None:
                handles = self._get_handles_widget()
                hit = self._hit_test_handle(event.position(), handles)
                if hit is not None:
                    self.setCursor(self._cursor_for_handle(hit))
                elif self._point_in_clip(event.position()):
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
            elif self.current_clip is not None and self._point_in_clip(event.position()):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

            super().mouseMoveEvent(event)
            return

        if self.current_clip is None or self._start_canvas_rect is None:
            return

        if self._drag_mode == "rot":
            if self._rot_center_widget is None:
                return
            dx_r = event.position().x() - self._rot_center_widget.x()
            dy_r = event.position().y() - self._rot_center_widget.y()
            if math.hypot(dx_r, dy_r) < 1e-6:
                return

            cur_angle = math.degrees(math.atan2(dy_r, dx_r))
            delta = ((cur_angle - self._rot_start_pointer_angle + 180.0) % 360.0) - 180.0
            new_angle = ((self._rot_start_clip_angle + delta + 180.0) % 360.0) - 180.0

            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                new_angle = round(new_angle / 15.0) * 15.0
                if new_angle <= -180.0:
                    new_angle += 360.0
            elif abs(new_angle) <= 2.0:
                new_angle = 0.0

            self.current_clip.rotation = float(new_angle)
            self._refresh_after_transform()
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
            raw_cx = raw_left + w / 2.0
            raw_cy = raw_top + h / 2.0

            rad = math.radians(self._start_rotation)
            abs_cos = abs(math.cos(rad))
            abs_sin = abs(math.sin(rad))
            half_bb_w = (w * abs_cos + h * abs_sin) / 2.0
            half_bb_h = (w * abs_sin + h * abs_cos) / 2.0

            snap_dx, _ = self._snap_axis_points(
                (raw_cx - half_bb_w, raw_cx, raw_cx + half_bb_w),
                targets_x,
                tol_x,
            )
            snap_dy, _ = self._snap_axis_points(
                (raw_cy - half_bb_h, raw_cy, raw_cy + half_bb_h),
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

            rendered_cx = base_x + round(self.current_clip.x) + draw_w / 2.0
            rendered_cy = base_y + round(self.current_clip.y) + draw_h / 2.0
            r_half_bb_w = (draw_w * abs_cos + draw_h * abs_sin) / 2.0
            r_half_bb_h = (draw_w * abs_sin + draw_h * abs_cos) / 2.0

            self._active_guides_x = self._collect_matching_guides(
                (rendered_cx - r_half_bb_w, rendered_cx, rendered_cx + r_half_bb_w),
                targets_x,
            )
            self._active_guides_y = self._collect_matching_guides(
                (rendered_cy - r_half_bb_h, rendered_cy, rendered_cy + r_half_bb_h),
                targets_y,
            )

            self._refresh_after_transform()
            return

        if self._drag_mode in self._HANDLE_LOCAL_SIGNS:
            min_dim = 16.0
            hx, hy = self._HANDLE_LOCAL_SIGNS[self._drag_mode]
            w0 = sr.width()
            h0 = sr.height()
            c0 = sr.center()

            rad = math.radians(self._start_rotation)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            dx_local = dx_c * cos_a + dy_c * sin_a
            dy_local = -dx_c * sin_a + dy_c * cos_a

            is_corner = (hx != 0.0 and hy != 0.0)
            raw_w = max(min_dim, w0 + hx * dx_local) if hx != 0.0 else w0
            raw_h = max(min_dim, h0 + hy * dy_local) if hy != 0.0 else h0

            if is_corner:
                keep_aspect = not bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                if self._image_natural_size is not None and self._image_natural_size[1] > 0:
                    aspect = self._image_natural_size[0] / self._image_natural_size[1]
                else:
                    aspect = w0 / max(1.0, h0)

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
            else:
                keep_aspect = False
                new_w = raw_w
                new_h = raw_h

            is_unrotated = abs(self._start_rotation) < 1e-4
            if is_unrotated:
                ax = sr.left() if hx > 0 else sr.right()
                ay = sr.top() if hy > 0 else sr.bottom()

                snap_dx, target_x = (None, None)
                snap_dy, target_y = (None, None)
                if hx != 0.0:
                    edge_x = ax + hx * new_w
                    snap_dx, target_x = self._snap_axis_points((edge_x,), targets_x, tol_x)
                if hy != 0.0:
                    edge_y = ay + hy * new_h
                    snap_dy, target_y = self._snap_axis_points((edge_y,), targets_y, tol_y)

                if is_corner and keep_aspect:
                    use_x = (
                        snap_dx is not None
                        and (target_x - ax) * hx >= min_dim
                        and (snap_dy is None or abs(snap_dx) / tol_x <= abs(snap_dy) / tol_y)
                    )
                    use_y = (
                        not use_x
                        and snap_dy is not None
                        and (target_y - ay) * hy >= min_dim
                    )
                    if use_x:
                        cand_w = (target_x - ax) * hx
                        cand_h = cand_w / aspect
                        if cand_h >= min_dim:
                            new_w, new_h = cand_w, cand_h
                    elif use_y:
                        cand_h = (target_y - ay) * hy
                        cand_w = cand_h * aspect
                        if cand_w >= min_dim:
                            new_w, new_h = cand_w, cand_h
                else:
                    if hx != 0.0 and snap_dx is not None and (target_x - ax) * hx >= min_dim:
                        new_w = (target_x - ax) * hx
                    if hy != 0.0 and snap_dy is not None and (target_y - ay) * hy >= min_dim:
                        new_h = (target_y - ay) * hy

            draw_w = max(1, round(new_w))
            draw_h = max(1, round(new_h))

            cx_local = hx * (draw_w - w0) / 2.0 if hx != 0.0 else 0.0
            cy_local = hy * (draw_h - h0) / 2.0 if hy != 0.0 else 0.0
            new_cx = c0.x() + cx_local * cos_a - cy_local * sin_a
            new_cy = c0.y() + cx_local * sin_a + cy_local * cos_a
            new_left = new_cx - draw_w / 2.0
            new_top = new_cy - draw_h / 2.0

            _, _, base_x, base_y = self._apply_clip_canvas_rect(
                new_left, new_top, draw_w, draw_h, save_size=True
            )

            if is_unrotated:
                rendered_left = base_x + round(self.current_clip.x)
                rendered_top = base_y + round(self.current_clip.y)
                gx_pts = ()
                gy_pts = ()
                if hx != 0.0:
                    gx_pts = (rendered_left + draw_w if hx > 0 else rendered_left,)
                if hy != 0.0:
                    gy_pts = (rendered_top + draw_h if hy > 0 else rendered_top,)
                self._active_guides_x = self._collect_matching_guides(gx_pts, targets_x)
                self._active_guides_y = self._collect_matching_guides(gy_pts, targets_y)
            else:
                self._active_guides_x = []
                self._active_guides_y = []

            self._refresh_after_transform()

    def _handle_mouse_release(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False
            self._drag_mode = None
            self.drag_start = None
            self.clip_start = None
            self._start_canvas_rect = None
            self._rot_center_widget = None
            self._active_guides_x = []
            self._active_guides_y = []
            self.update()

        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)

        if not self._selected or self.current_clip is None:
            return

        handles = self._get_handles_widget()
        if handles is None:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipRect(self.contentsRect())

        pm_rect = self._get_pixmap_rect()
        if pm_rect is not None and self.dragging and self._drag_mode != "rot":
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
                    QPointF(wx, pm_rect.bottom()),
                )

            for gy in self._active_guides_y:
                wy = pm_rect.y() + gy * sy
                painter.drawLine(
                    QPointF(pm_rect.left(), wy),
                    QPointF(pm_rect.right(), wy),
                )

        pen = QPen(QColor("#8b5cf6"), 1.5)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        poly = QPolygonF([
            handles["tl"],
            handles["tr"],
            handles["br"],
            handles["bl"],
        ])
        painter.drawPolygon(poly)
        painter.drawLine(handles["tc"], handles["rot"])

        angle = self._get_clip_rotation()
        handle_size = 9.0
        half = handle_size / 2.0
        painter.setPen(QPen(QColor("#8b5cf6"), 1.5))
        painter.setBrush(QBrush(QColor("#ffffff")))

        for key in self._HANDLE_LOCAL_SIGNS:
            pt = handles[key]
            painter.save()
            painter.translate(pt)
            painter.rotate(angle)
            painter.drawRect(QRectF(-half, -half, handle_size, handle_size))
            painter.restore()

        rot_pt = handles["rot"]
        rot_r = 5.5
        painter.drawEllipse(rot_pt, rot_r, rot_r)

        if self.dragging and self._drag_mode == "rot":
            label = f"{angle:.1f}°"
            font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(label) + 12
            th = fm.height() + 6
            cr = self.contentsRect()
            bx = max(cr.left() + 4, min(cr.right() - tw - 4, rot_pt.x() + 12))
            by = max(cr.top() + 4, min(cr.bottom() - th - 4, rot_pt.y() - th / 2.0))
            badge = QRectF(bx, by, tw, th)
            painter.setPen(QPen(QColor("#8b5cf6"), 1.0))
            painter.setBrush(QBrush(QColor(18, 16, 32, 220)))
            painter.drawRoundedRect(badge, 4.0, 4.0)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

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
        self._active_clips = []
        self._layer_rects = {}
        self._layer_natural_sizes = {}
        self._layer_images = {}
        self._video_frames = {}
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
            angle = self._get_clip_rotation()

            image = self.engine.image_load(os.fsencode(path))
            if not image:
                self._image_canvas_rect = None
                self._image_natural_size = None
                return

            frame = None
            try:
                image_width = image.contents.width
                image_height = image.contents.height
                if image_width <= 0 or image_height <= 0:
                    self._image_canvas_rect = None
                    self._image_natural_size = None
                    return

                if abs(angle) >= 1e-6:
                    data = ctypes.string_at(
                        image.contents.pixels,
                        image.contents.stride * image_height,
                    )
                    qimg = QImage(
                        data,
                        image_width,
                        image_height,
                        image.contents.stride,
                        QImage.Format.Format_RGBA8888,
                    ).copy()
                    self._render_qimage_on_canvas(qimg)
                    return

                frame = self.engine.frame_create(width, height)
                if not frame:
                    self._image_canvas_rect = None
                    self._image_natural_size = None
                    return

                self.engine.frame_fill(frame, 0, 0, 0, 255)

                _, _, x, y, draw_width, draw_height = self._compute_clip_rect(
                    image_width, image_height
                )

                self.engine.image_draw_scaled(
                    frame,
                    image,
                    x,
                    y,
                    draw_width,
                    draw_height,
                )

                self.show_engine_frame(frame)

            finally:
                if frame:
                    self.engine.frame_destroy(frame)
                self.engine.image_destroy(image)

            return

        if self._video_frame is not None:
            self._render_qimage_on_canvas(self._video_frame)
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
        self._render_qimage_on_canvas(qimg)
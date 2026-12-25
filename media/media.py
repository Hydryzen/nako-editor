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

from PySide6.QtGui import QImage, QPixmap

from PySide6.QtWidgets import (
    QLabel,
    QSizePolicy
)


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

    def __init__(self):
        super().__init__()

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

        pix = QPixmap.fromImage(img)

        self.setPixmap(
            pix.scaled(
                self.width() - 8,
                self.height() - 8,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

    def _get_cap(self, path: str):
        if self._cap is not None and self._cap_path == path:
            return self._cap

        if self._cap is not None:
            self._cap.release()

        self._cap = cv2.VideoCapture(path)
        self._cap_path = path

        return self._cap

    def show_frame(self, path: str, time: float):

        if is_image_file(path):

            if self._cap is not None:
                self._cap.release()
                self._cap = None
                self._cap_path = None

            img = QImage(path)

            if img.isNull():
                return

            pix = QPixmap.fromImage(img)

            self.setPixmap(
                pix.scaled(
                    self.width() - 8,
                    self.height() - 8,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
            )

            return

        cap = self._get_cap(path)

        if not cap.isOpened():
            return

        cap.set(
            cv2.CAP_PROP_POS_MSEC,
            max(0.0, time) * 1000
        )

        ok, frame = cap.read()

        if not ok:
            return

        frame = cv2.cvtColor(
            frame,
            cv2.COLOR_BGR2RGB
        )

        h, w, ch = frame.shape

        img = QImage(
            frame.data,
            w,
            h,
            ch * w,
            QImage.Format.Format_RGB888
        ).copy()

        pix = QPixmap.fromImage(img)

        self.setPixmap(
            pix.scaled(
                self.width() - 8,
                self.height() - 8,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

# ============================================================
# VIDEO EXPORT
# ============================================================


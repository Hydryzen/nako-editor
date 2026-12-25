
import runpy
import functools
from debugger import info, exception
from debugger import (
    install,
    info,
    exception,
    logger,
)

install()

from playback.controller import PlaybackController
from timeline.timeline import TimelineView

from ui.ui import MediaCard, EditorUI
import ctypes
import os

from PySide6.QtCore import QTimer


# ============================================================
# 1. INSTRUMENTACIÓN GENERAL
# ============================================================

def trace_method(cls, method_name):
    original = getattr(cls, method_name)

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):
        info(
            "PLAYBACK",
            f"{method_name} called | "
            f"args={args!r} kwargs={kwargs!r}"
        )

        try:
            result = original(self, *args, **kwargs)

            info(
                "PLAYBACK",
                f"{method_name} completed | "
                f"result={result!r}"
            )

            return result

        except Exception:
            exception(
                "PLAYBACK",
                f"Exception in {method_name}"
            )
            raise

    setattr(cls, method_name, wrapper)


for method_name in (
    "preview_clip_at",
    "toggle_play",
    "seek_relative",
    "stop",
    "_advance_to_next_clip",
):
    trace_method(PlaybackController, method_name)


# ============================================================
# 2. DIAGNÓSTICO DE PLAY
# ============================================================

original_toggle = PlaybackController.toggle_play


@functools.wraps(original_toggle)
def debug_toggle(self, *args, **kwargs):

    info(
        "PLAY_DIAGNOSTIC",
        f"BEFORE | "
        f"state={self.player.playbackState()} | "
        f"status={self.player.mediaStatus()} | "
        f"position={self.player.position()} | "
        f"source={self.player.source().toString()}"
    )

    result = original_toggle(self, *args, **kwargs)

    info(
        "PLAY_DIAGNOSTIC",
        f"AFTER | "
        f"state={self.player.playbackState()} | "
        f"status={self.player.mediaStatus()} | "
        f"position={self.player.position()}"
    )

    return result


PlaybackController.toggle_play = debug_toggle


# ============================================================
# 3. DIAGNÓSTICO DE FUENTE Y CLIP
# ============================================================

original_preview = PlaybackController.preview_clip_at


@functools.wraps(original_preview)
def debug_preview(self, timeline_time, autoplay=False):

    project = self.get_project()

    for clip in project.clips:
        clip_end = clip.timeline_start + clip.duration

        if clip.timeline_start <= timeline_time < clip_end:

            current_src = self.player.source().toLocalFile()

            info(
                "SOURCE_COMPARE",
                f"current_src={current_src!r} | "
                f"clip.source={clip.source!r} | "
                f"equal={current_src == clip.source} | "
                f"loading={self._loading_source} | "
                f"autoplay={autoplay}"
            )

            break

    return original_preview(
        self,
        timeline_time,
        autoplay
    )


PlaybackController.preview_clip_at = debug_preview


# ============================================================
# 4. DIAGNÓSTICO DEL CURSOR AL PULSAR PLAY
# ============================================================

original_toggle_play = PlaybackController.toggle_play


@functools.wraps(original_toggle_play)
def debug_toggle_play(self, *args, **kwargs):

    timeline = self.get_timeline()

    if timeline is not None:

        pps = timeline.pps
        cursor_x = timeline.cursor_x

        seconds = cursor_x / pps if pps else 0.0

        info(
            "CURSOR_DEBUG",
            f"cursor_x={cursor_x:.2f} | "
            f"pps={pps:.2f} | "
            f"seconds={seconds:.3f}"
        )

    return original_toggle_play(
        self,
        *args,
        **kwargs
    )


PlaybackController.toggle_play = debug_toggle_play


# ============================================================
# 5. DIAGNÓSTICO DE SEÑALES DEL REPRODUCTOR
# ============================================================

original_init = PlaybackController.__init__


@functools.wraps(original_init)
def debug_init(self, *args, **kwargs):

    try:

        original_init(self, *args, **kwargs)

        player = self.player

        player.errorOccurred.connect(
            lambda err, msg: info(
                "PLAYBACK_ERROR",
                f"Error: {err} | Description: {msg}"
            )
        )

        player.mediaStatusChanged.connect(
            lambda status: info(
                "PLAYBACK_STATE",
                f"Media status: {status}"
            )
        )

        player.playbackStateChanged.connect(
            lambda state: info(
                "PLAYBACK_STATE",
                f"Playback state: {state}"
            )
        )

        player.durationChanged.connect(
            lambda duration: info(
                "PLAYBACK_STATE",
                f"Duration: {duration} ms"
            )
        )

        player.sourceChanged.connect(
            lambda source: info(
                "PLAYBACK_STATE",
                f"Source: {source.toString()}"
            )
        )

        info(
            "PLAYBACK",
            "PlaybackController initialized"
        )

    except Exception:

        exception(
            "PLAYBACK",
            "PlaybackController initialization failed"
        )

        raise


PlaybackController.__init__ = debug_init


# ============================================================
# 6. DIAGNÓSTICO DE CLICS EN LA TIMELINE
# ============================================================

original_mouse_press = TimelineView.mousePressEvent


@functools.wraps(original_mouse_press)
def debug_mouse_press(self, event):

    pos = event.position().toPoint()
    scene_pos = self.mapToScene(pos)
    item = self.itemAt(pos)

    info(
        "MOUSE_DEBUG",
        f"ENTER | "
        f"button={event.button()} | "
        f"scene_x={scene_pos.x():.2f} | "
        f"cursor_before={self.cursor_x:.2f} | "
        f"item={type(item).__name__ if item else None}"
    )

    result = original_mouse_press(self, event)

    info(
        "MOUSE_DEBUG",
        f"EXIT | cursor_after={self.cursor_x:.2f}"
    )

    return result


TimelineView.mousePressEvent = debug_mouse_press


# ============================================================
# 7. DIAGNÓSTICO DE positionChanged
# ============================================================

original_position_changed = PlaybackController._on_position_changed


@functools.wraps(original_position_changed)
def debug_position_changed(self, position_ms):

    timeline = self.get_timeline()
    clip = self._active_clip

    info(
        "POSITION_DEBUG",
        f"position_ms={position_ms} | "
        f"loading={self._loading_source} | "
        f"pending_seek={self._pending_seek} | "
        f"player_position={self.player.position()} | "
        f"active_clip_start={clip.timeline_start if clip else None} | "
        f"active_clip_source_in={clip.source_in if clip else None} | "
        f"cursor_before={timeline.cursor_x if timeline else None}"
    )

    result = original_position_changed(
        self,
        position_ms
    )

    info(
        "POSITION_DEBUG",
        f"cursor_after={timeline.cursor_x if timeline else None}"
    )

    return result


PlaybackController._on_position_changed = debug_position_changed


# ============================================================
# 9. DIAGNÓSTICO INTERNO DE _on_media_status
# ============================================================

original_media_status = PlaybackController._on_media_status


@functools.wraps(original_media_status)
def debug_media_status(self, status):

    info(
        "MEDIA_STATUS_DEBUG",
        f"BEFORE | "
        f"status={status} | "
        f"loading={self._loading_source} | "
        f"pending_seek={self._pending_seek} | "
        f"position={self.player.position()} | "
        f"state={self.player.playbackState()} | "
        f"source={self.player.source().toString()}"
    )

    result = original_media_status(self, status)

    info(
        "MEDIA_STATUS_DEBUG",
        f"AFTER | "
        f"status={status} | "
        f"loading={self._loading_source} | "
        f"pending_seek={self._pending_seek} | "
        f"position={self.player.position()} | "
        f"state={self.player.playbackState()}"
    )

    return result


PlaybackController._on_media_status = debug_media_status


# ============================================================
# 10. DIAGNÓSTICO DE preview_clip_at
# ============================================================

previous_preview = PlaybackController.preview_clip_at


@functools.wraps(previous_preview)
def inspect_preview(self, timeline_time, autoplay=False):

    source_before = self.player.source().toLocalFile()

    info(
        "PREVIEW_INTERNAL",
        f"BEFORE | "
        f"time={timeline_time:.3f} | "
        f"autoplay={autoplay} | "
        f"loading={self._loading_source} | "
        f"pending={self._pending_seek} | "
        f"source={source_before!r}"
    )

    result = previous_preview(
        self,
        timeline_time,
        autoplay
    )

    source_after = self.player.source().toLocalFile()

    info(
        "PREVIEW_INTERNAL",
        f"AFTER | "
        f"loading={self._loading_source} | "
        f"pending={self._pending_seek} | "
        f"position={self.player.position()} | "
        f"state={self.player.playbackState()} | "
        f"source={source_after!r}"
    )

    return result


PlaybackController.preview_clip_at = inspect_preview

# ============================================================
# 11. SEGUIMIENTO DE _active_clip
# ============================================================

original_preview_active = PlaybackController.preview_clip_at


@functools.wraps(original_preview_active)
def trace_active_clip(self, timeline_time, autoplay=False):

    info(
        "ACTIVE_CLIP",
        f"BEFORE | "
        f"active_clip={self._active_clip!r} | "
        f"time={timeline_time}"
    )

    result = original_preview_active(
        self,
        timeline_time,
        autoplay
    )

    info(
        "ACTIVE_CLIP",
        f"AFTER | "
        f"active_clip={self._active_clip!r} | "
        f"loading={self._loading_source}"
    )

    return result


PlaybackController.preview_clip_at = trace_active_clip


original_stop = PlaybackController.stop


@functools.wraps(original_stop)
def trace_stop(self, *args, **kwargs):

    info(
        "ACTIVE_CLIP",
        f"STOP CALLED | active_clip={self._active_clip!r}"
    )

    return original_stop(self, *args, **kwargs)


PlaybackController.stop = trace_stop

# ============================================================
# 10. DIAGNÓSTICO DE CLICS EN MEDIA CARD
# ============================================================

original_media_mouse_press = MediaCard.mousePressEvent


@functools.wraps(original_media_mouse_press)
def debug_media_mouse_press(self, event):

    info(
        "MEDIA_CLICK_DEBUG",
        f"CLICK RECEIVED | "
        f"button={event.button()} | "
        f"path={self.path!r} | "
        f"selected_before={self.selected}"
    )

    result = original_media_mouse_press(self, event)

    info(
        "MEDIA_CLICK_DEBUG",
        f"CLICK PROCESSED | "
        f"path={self.path!r} | "
        f"selected_after={self.selected}"
    )

    return result


MediaCard.mousePressEvent = debug_media_mouse_press

# ============================================================
# 12. PRUEBA DE FRAMEBUFFER NATIVO
# ============================================================

class Frame(ctypes.Structure):
    _fields_ = [
        ("pixels", ctypes.POINTER(ctypes.c_ubyte)),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("stride", ctypes.c_int),
    ]

class Image(ctypes.Structure):
    _fields_ = [
        ("pixels", ctypes.POINTER(ctypes.c_ubyte)),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("stride", ctypes.c_int),
    ]

engine_path = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "engine", "build", "engine.dll"
)

engine = ctypes.CDLL(engine_path)

engine.frame_create.argtypes = [ctypes.c_int, ctypes.c_int]
engine.frame_create.restype = ctypes.POINTER(Frame)

engine.frame_fill.argtypes = [
    ctypes.POINTER(Frame),
    ctypes.c_ubyte,
    ctypes.c_ubyte,
    ctypes.c_ubyte,
    ctypes.c_ubyte
]

engine.frame_destroy.argtypes = [ctypes.POINTER(Frame)]
engine.frame_destroy.restype = None

engine.image_create.argtypes = [ctypes.c_int, ctypes.c_int]
engine.image_create.restype = ctypes.POINTER(Image)

engine.image_destroy.argtypes = [ctypes.POINTER(Image)]
engine.image_destroy.restype = None

original_ui_init = EditorUI.__init__


@functools.wraps(original_ui_init)
def debug_ui_init(self, window):

    original_ui_init(self, window)

    def test_framebuffer():

        frame = None

        try:
            info("ENGINE_TEST", "Creating framebuffer")

            frame = engine.frame_create(640, 360)

            if not frame:
                raise RuntimeError("Framebuffer allocation failed")

            engine.frame_fill(frame, 255, 0, 0, 255)

            info("ENGINE_TEST", "Displaying native framebuffer")

            self.preview_stack.setCurrentWidget(self.image_preview)
            self.image_preview.show_engine_frame(frame)

            info("ENGINE_TEST", "Framebuffer displayed successfully")

        except Exception:
            exception("ENGINE_TEST", "Framebuffer test failed")

        finally:
            if frame:
                engine.frame_destroy(frame)
                info("ENGINE_TEST", "Framebuffer memory released")
        image = None

        try:
            info("ENGINE_TEST", "Creating native image")

            image = engine.image_create(800, 600)

            if not image:
                raise RuntimeError("Image allocation failed")

            info(
                "ENGINE_TEST",
                f"Image dimensions: {image.contents.width}x{image.contents.height}"
            )

            info(
                "ENGINE_TEST",
                f"Image stride: {image.contents.stride}"
            )

        except Exception:
            exception("ENGINE_TEST", "Image test failed")
            raise

        finally:
            if image:
                engine.image_destroy(image)
                info("ENGINE_TEST", "Image memory released")

    QTimer.singleShot(0, test_framebuffer)


EditorUI.__init__ = debug_ui_init

# ============================================================
# 9. EJECUTAR LA APLICACIÓN
# ============================================================

try:

    runpy.run_path(
        "editor.py",
        run_name="__main__"
    )

except SystemExit:

    raise

except Exception:

    exception(
        "SYSTEM",
        "Application terminated"
    )

    raise

finally:

    info(
        "SYSTEM",
        "Debug session finished"
    )

    for handler in logger.handlers:
        handler.flush()

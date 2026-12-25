import runpy
import functools
import ctypes
import os
from debugger import install, info, exception, logger
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
install()
from playback.controller import PlaybackController
from timeline.timeline import TimelineView
from ui.ui import MediaCard
from ui.ui import MediaCard # O desde donde la estés importando
from debugger import info

#info("DRAG", f"CLICK | current_clip={self.current_clip}")

# ============================================================
# 1. HERRAMIENTAS DE INSTRUMENTACIÓN
# ============================================================

def trace_call(category, method, pre_msg=None, post_msg=None):
    """Decorador genérico para registrar entrada y salida."""

    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        if pre_msg:
            info(category, pre_msg(args, kwargs))
        else:
            info(category, f"CALL {method.__name__}")

        try:
            result = method(*args, **kwargs)

            if post_msg:
                info(category, post_msg(result))
            else:
                info(category, f"RETURN {method.__name__}")

            return result

        except Exception:
            exception(category, f"EXCEPTION in {method.__name__}")
            raise

    return wrapper


def patch_method(cls, method_name, wrapper_func):
    original = getattr(cls, method_name)
    setattr(cls, method_name, wrapper_func(original))


# ============================================================
# 2. APLICACIÓN DE DIAGNÓSTICOS
# ============================================================

# --- PlaybackController General ---

simple_methods = ["seek_relative", "stop", "_advance_to_next_clip"]

for method_name in simple_methods:
    if hasattr(PlaybackController, method_name):
        patch_method(
            PlaybackController,
            method_name,
            lambda m: trace_call("PLAYBACK", m)
        )


# --- Diagnóstico de Play ---

def make_play_diagnostic(original):

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):

        info(
            "PLAY_DIAGNOSTIC",
            f"BEFORE | state={self.player.playbackState()} "
            f"| status={self.player.mediaStatus()}"
        )

        try:
            result = original(self, *args, **kwargs)

            info(
                "PLAY_DIAGNOSTIC",
                f"AFTER | state={self.player.playbackState()}"
            )

            return result

        except Exception:
            exception("PLAY_DIAGNOSTIC", "Error en toggle_play")
            raise

    return wrapper


patch_method(
    PlaybackController,
    "toggle_play",
    make_play_diagnostic
)


# --- Diagnóstico de Fuente ---

def make_preview_debugger(original):

    @functools.wraps(original)
    def wrapper(self, timeline_time, autoplay=False):

        project = self.get_project()

        for clip in project.clips:
            if clip.timeline_start <= timeline_time < clip.timeline_start + clip.duration:

                current_src = self.player.source().toLocalFile()

                info(
                    "SOURCE_COMPARE",
                    f"src={current_src!r} | clip={clip.source!r}"
                )

                break

        return original(self, timeline_time, autoplay)

    return wrapper


patch_method(
    PlaybackController,
    "preview_clip_at",
    make_preview_debugger
)


# --- Diagnóstico de Cursor al Play ---

def make_cursor_debugger(original):

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):

        timeline = self.get_timeline()

        if timeline:
            secs = timeline.cursor_x / timeline.pps if timeline.pps else 0

            info(
                "CURSOR_DEBUG",
                f"x={timeline.cursor_x:.2f} | s={secs:.3f}"
            )

        return original(self, *args, **kwargs)

    return wrapper


patch_method(
    PlaybackController,
    "toggle_play",
    make_cursor_debugger
)


# --- Señales del Player ---

def make_init_debugger(original):

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):

        original(self, *args, **kwargs)

        p = self.player

        p.errorOccurred.connect(
            lambda e, m: info("PLAYBACK_ERROR", f"{e}: {m}")
        )

        p.mediaStatusChanged.connect(
            lambda s: info("PLAYBACK_STATE", f"Media: {s}")
        )

        p.playbackStateChanged.connect(
            lambda s: info("PLAYBACK_STATE", f"State: {s}")
        )

        info("PLAYBACK", "Initialized")

    return wrapper


patch_method(
    PlaybackController,
    "__init__",
    make_init_debugger
)


# --- Mouse Events ---

def make_mouse_debugger(category):

    def decorator(original):

        @functools.wraps(original)
        def wrapper(self, event):

            pos = event.position().toPoint()

            item = self.itemAt(pos) if hasattr(self, "itemAt") else None

            info(
                category,
                f"CLICK | x={pos.x()} "
                f"| item={type(item).__name__ if item else 'None'}"
            )

            return original(self, event)

        return wrapper

    return decorator


if hasattr(TimelineView, "mousePressEvent"):
    patch_method(
        TimelineView,
        "mousePressEvent",
        make_mouse_debugger("MOUSE_DEBUG")
    )


if hasattr(MediaCard, "mousePressEvent"):
    patch_method(
        MediaCard,
        "mousePressEvent",
        make_mouse_debugger("MEDIA_CLICK")
    )


# --- Position Changed ---

def make_pos_changed_debugger(original):

    @functools.wraps(original)
    def wrapper(self, position_ms):

        clip = self._active_clip

        info(
            "POSITION_DEBUG",
            f"ms={position_ms} "
            f"| clip_start={clip.timeline_start if clip else None}"
        )

        return original(self, position_ms)

    return wrapper


if hasattr(PlaybackController, "_on_position_changed"):
    patch_method(
        PlaybackController,
        "_on_position_changed",
        make_pos_changed_debugger
    )


# ============================================================
# 3. MOTOR NATIVO
# ============================================================

# Una sola estructura para Frame e Image.
class Buffer(ctypes.Structure):
    _fields_ = [
        ("pixels", ctypes.POINTER(ctypes.c_ubyte)),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("stride", ctypes.c_int)
    ]


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

ENGINE_PATH = os.path.join(
    BASE_DIR, "engine", "build", "engine.dll"
)

IMAGE_PATH = os.path.join(BASE_DIR, "ruka.png")

engine = ctypes.CDLL(ENGINE_PATH)


# Declaraciones de funciones nativas

engine.image_load.argtypes = [ctypes.c_char_p]
engine.image_load.restype = ctypes.POINTER(Buffer)

engine.image_destroy.argtypes = [ctypes.POINTER(Buffer)]
engine.image_destroy.restype = None

engine.frame_create.argtypes = [ctypes.c_int, ctypes.c_int]
engine.frame_create.restype = ctypes.POINTER(Buffer)

engine.frame_destroy.argtypes = [ctypes.POINTER(Buffer)]
engine.frame_destroy.restype = None

engine.image_draw.argtypes = [
    ctypes.POINTER(Buffer),
    ctypes.POINTER(Buffer),
    ctypes.c_int,
    ctypes.c_int
]
engine.image_draw.restype = None
engine.frame_fill.argtypes = [
    ctypes.POINTER(Buffer),
    ctypes.c_ubyte,
    ctypes.c_ubyte,
    ctypes.c_ubyte,
    ctypes.c_ubyte
]
engine.frame_fill.restype = None

engine.image_draw_scaled.argtypes = [
    ctypes.POINTER(Buffer),
    ctypes.POINTER(Buffer),
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int
]
engine.image_draw_scaled.restype = None

engine.image_create.argtypes = [ctypes.c_int, ctypes.c_int]
engine.image_create.restype = ctypes.POINTER(Buffer)

# ============================================================
# 4. PRUEBAS DEL MOTOR
# ============================================================

def test_image_loading(engine, path):

    info("ENGINE_TEST", f"Loading image: {path}")

    image = engine.image_load(os.fsencode(path))

    if not image:
        raise RuntimeError(f"Could not load image: {path}")

    try:
        width = image.contents.width
        height = image.contents.height
        stride = image.contents.stride

        info("ENGINE_TEST", f"Dimensions: {width}x{height}")
        info("ENGINE_TEST", f"Stride: {stride}")

        if stride != width * 4:
            raise RuntimeError("Unexpected RGBA stride")

        info("ENGINE_TEST", "Image loaded successfully")

    finally:
        engine.image_destroy(image)
        info("ENGINE_TEST", "Image memory released")


def test_image_draw(engine, path):

    info("ENGINE_TEST", "Testing image_draw")

    frame = engine.frame_create(1920, 1080)
    image = engine.image_load(os.fsencode(path))

    try:
        if not frame or not image:
            raise RuntimeError("Could not create frame or load image")

        src = image.contents
        dst = frame.contents

        if src.width > dst.width or src.height > dst.height:
            raise RuntimeError("Image does not fit inside frame")

        engine.image_draw(frame, image, 0, 0)

        src_address = ctypes.cast(
            src.pixels, ctypes.c_void_p
        ).value

        dst_address = ctypes.cast(
            dst.pixels, ctypes.c_void_p
        ).value

        for y in range(src.height):

            source_row = ctypes.string_at(
                src_address + y * src.stride,
                src.stride
            )

            frame_row = ctypes.string_at(
                dst_address + y * dst.stride,
                src.stride
            )

            if source_row != frame_row:
                raise RuntimeError(f"Pixel mismatch on row {y}")

        info("ENGINE_TEST", "image_draw pixel verification successful")

    finally:
        if image:
            engine.image_destroy(image)

        if frame:
            engine.frame_destroy(frame)

def test_image_draw_scaled(engine):
    info("ENGINE_TEST", "Testing image_draw_scaled")

    frame = engine.frame_create(4, 4)
    image = engine.image_create(2, 2)

    try:
        if not frame or not image:
            raise RuntimeError("Could not create frame or image")

        # Imagen roja opaca de 2x2.
        engine.frame_fill(image, 255, 0, 0, 255)

        # Dibujarla escalada a 4x4.
        engine.image_draw_scaled(frame, image, 0, 0, 4, 4)

        pixels = ctypes.string_at(
            frame.contents.pixels,
            frame.contents.stride * frame.contents.height
        )

        for i in range(0, len(pixels), 4):
            if list(pixels[i:i + 4]) != [255, 0, 0, 255]:
                raise RuntimeError(
                    f"Unexpected pixel at offset {i}: {list(pixels[i:i + 4])}"
                )

        info("ENGINE_TEST", "image_draw_scaled verification successful")

    finally:
        if image:
            engine.image_destroy(image)

        if frame:
            engine.frame_destroy(frame)

def test_alpha_blending(engine):

    info("ENGINE_TEST", "Testing alpha blending")

    frame = engine.frame_create(1, 1)
    image = engine.frame_create(1, 1)

    try:
        # Fondo azul
        engine.frame_fill(frame, 0, 0, 255, 255)

        # Imagen roja semitransparente
        engine.frame_fill(image, 255, 0, 0, 128)

        engine.image_draw(frame, image, 0, 0)

        pixel = bytes(frame.contents.pixels[:4])

        info("ENGINE_TEST", f"Blended pixel: {list(pixel)}")

        expected = [128, 0, 126, 255]

        if list(pixel) != expected:
            raise RuntimeError(
                f"Unexpected blending result: {list(pixel)}"
            )

        info("ENGINE_TEST", "Alpha blending successful")

    finally:
        engine.frame_destroy(image)
        engine.frame_destroy(frame)


# ============================================================
# DIAGNÓSTICO DE ARRASTRE EN MEDIA CARD
# ============================================================

original_mouse_press = MediaCard.mousePressEvent
original_mouse_move = MediaCard.mouseMoveEvent

@functools.wraps(original_mouse_press)
def debug_media_press(self, event):
    if event.button() == Qt.MouseButton.LeftButton:
        info("DRAG", f"Mouse PRESSED on card: {self.path}")
    return original_mouse_press(self, event)

@functools.wraps(original_mouse_move)
def debug_media_move(self, event):
    # Solo logueamos si se está moviendo con el botón izquierdo pulsado
    if event.buttons() & Qt.MouseButton.LeftButton:
        current_pos = event.position().toPoint()
        # Calculamos la distancia manualmente para el log
        start = getattr(self, '_drag_start', None)
        if start is not None:
            dist = (current_pos - start).manhattanLength()
            threshold = QApplication.startDragDistance()
            info("DRAG", f"Moving... Dist: {dist:.0f} / Threshold: {threshold}")
            
            if dist >= threshold:
                info("DRAG", ">>> DRAG TRIGGERED <<<")
                
    return original_mouse_move(self, event)

# Aplicamos los parches
MediaCard.mousePressEvent = debug_media_press
MediaCard.mouseMoveEvent = debug_media_move


# ============================================================
# DIAGNÓSTICO DE RECEPCIÓN EN PREVIEW
# ============================================================
from ui.ui import PreviewWidget # Asegúrate de importar tu widget de preview

original_drag_enter = PreviewWidget.dragEnterEvent if hasattr(PreviewWidget, 'dragEnterEvent') else None
original_drop = PreviewWidget.dropEvent if hasattr(PreviewWidget, 'dropEvent') else None

def debug_drag_enter(self, event):
    info("DROP_ZONE", f"Something is hovering over me! Formats: {event.mimeData().formats()}")
    event.acceptProposedAction() # ¡IMPORTANTE! Esto le dice a Qt "aquí se puede soltar"
    if original_drag_enter:
        original_drag_enter(self, event)

def debug_drop(self, event):
    info("DROP_ZONE", f"ITEM DROPPED! Data: {event.mimeData().text()}")
    if original_drop:
        original_drop(self, event)

if hasattr(PreviewWidget, 'dragEnterEvent'):
    PreviewWidget.dragEnterEvent = debug_drag_enter
if hasattr(PreviewWidget, 'dropEvent'):
    PreviewWidget.dropEvent = debug_drop

# Ejecutar pruebas

try:
    test_image_loading(engine, IMAGE_PATH)
    test_image_draw(engine, IMAGE_PATH)
    test_alpha_blending(engine)
    test_image_draw_scaled(engine)

except Exception:
    exception("ENGINE_TEST", "Native engine test failed")
    raise


# ============================================================
# 5. EJECUCIÓN
# ============================================================

try:
    runpy.run_path("editor.py", run_name="__main__")

except SystemExit:
    pass

except Exception:
    exception("SYSTEM", "App terminated")

finally:
    for handler in logger.handlers:
        handler.flush()

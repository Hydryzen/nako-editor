"""Puntos donde el editor puede cambiar según la plataforma.

Aquí están los valores de escritorio (Windows). En móvil los reemplaza
mobile/support.py; el resto del editor no necesita saber en cuál está.
"""
import os

IS_ANDROID = "ANDROID_ARGUMENT" in os.environ
# NAKO_MOBILE=1 permite probar la interfaz móvil en el escritorio.
IS_MOBILE = IS_ANDROID or os.environ.get("NAKO_MOBILE") == "1"


def engine_library(default: str) -> str:
    return default


def add_dll_directory(folder: str):
    """Windows: localizar las DLL de FFmpeg que necesita el engine."""
    if hasattr(os, "add_dll_directory"):
        return os.add_dll_directory(folder)
    return None


def tool_path(name: str):
    """Ruta propia de ffmpeg/ffprobe; None = buscarlo como siempre."""
    return None


def install_interface(window) -> None:
    from ui.workspace import install_workspace
    install_workspace(window)


def show_window(window) -> None:
    window.show()


def import_file(parent, path: str) -> str:
    return path


def local_output(path: str, default_name: str) -> str:
    return path


def publish(local_path: str, chosen: str, parent=None) -> None:
    pass


def run_blocking(parent, label: str, task) -> None:
    task()


def preview_size(width: int, height: int):
    return width, height


def tick_interval(default_ms: int) -> int:
    return default_ms


def edge_width(default: float, width: float) -> float:
    """Ancho de los bordes que se arrastran para recortar un clip."""
    return default


def export_error_detail(stderr: str, default: str) -> str:
    return default


# Arrastrar tarjetas con el ratón (en pantalla táctil estorba al desplazamiento).
CARD_DRAG = True

if IS_MOBILE:
    from mobile.support import *  # noqa: E402,F401,F403

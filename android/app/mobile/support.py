"""Versiones móviles de los puntos definidos en platform_support.py."""
import filecmp
import os
import re
import shutil
import uuid
from contextlib import contextmanager

from platform_support import IS_ANDROID

__all__ = [
    "CARD_DRAG", "edge_width", "engine_library", "export_error_detail", "import_file",
    "install_interface", "local_input", "local_output", "native_lib_dir", "preview_size",
    "publish", "run_blocking", "show_window", "tick_interval", "tool_path",
]

CARD_DRAG = False
# El preview se compone a media resolución; la exportación no cambia.
PREVIEW_SCALE = 0.5


def native_lib_dir() -> str:
    """Carpeta donde Android extrae los .so del APK."""
    with open("/proc/self/maps", encoding="utf-8") as maps:
        for line in maps:
            path = line.split()[-1]
            # libpython viene del APK y ya está cargada cuando corre este código.
            if path.startswith("/data/app/") and "/libpython" in path:
                return os.path.dirname(path)
    raise RuntimeError("No se encontró la carpeta de librerías nativas")


def engine_library(default: str) -> str:
    """Ruta del engine; prepara además la búsqueda de sus dependencias."""
    if IS_ANDROID:
        return os.path.join(native_lib_dir(), "libengine.so")
    return default


def _storage(name: str) -> str:
    base = os.environ.get("ANDROID_PRIVATE") or os.path.expanduser("~")
    folder = os.path.join(base, name, uuid.uuid4().hex[:8])
    os.makedirs(folder, exist_ok=True)
    return folder


def _display_name(uri: str, fallback: str) -> str:
    from PySide6.QtCore import QFileInfo

    name = QFileInfo(uri).fileName() or fallback
    return re.sub(r'[\\/:*?"<>|]', "_", name)


def _copy(source: str, target: str, tick=None) -> None:
    """Copia por bloques entre rutas y URIs content:// (QFile entiende ambas)."""
    from PySide6.QtCore import QFile, QFileDevice, QIODevice

    reader, writer = QFile(source), QFile(target)
    if not reader.open(QIODevice.OpenModeFlag.ReadOnly):
        raise OSError(f"No se pudo leer: {source}")
    if not writer.open(QIODevice.OpenModeFlag.WriteOnly | QIODevice.OpenModeFlag.Truncate):
        raise OSError(f"No se pudo escribir: {target}")
    expected, copied = reader.size(), 0
    try:
        while True:
            block = reader.read(1024 * 1024)
            if block.isEmpty():
                break
            if writer.write(block) != block.size():
                raise OSError("Escritura incompleta (¿sin espacio?)")
            copied += block.size()
            if tick:
                tick(copied, expected)
        # Un bloque vacío también puede ser un fallo de lectura (archivo en la nube).
        if reader.error() != QFileDevice.FileError.NoError or (expected > 0 and copied < expected):
            raise OSError("Lectura incompleta del archivo original")
        if not writer.flush():
            raise OSError("Escritura incompleta (¿sin espacio?)")
    finally:
        writer.close()
        reader.close()


def local_input(path: str, tick=None) -> str:
    """FFmpeg no abre content://, así que se copia al almacenamiento de la app.

    Importar otra vez el mismo archivo reutiliza la copia anterior.
    """
    if not path.startswith("content:"):
        return path
    name = _display_name(path, "medio")
    folder = _storage("medios")
    target = os.path.join(folder, name)
    try:
        _copy(path, target, tick)
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    for other in os.listdir(os.path.dirname(folder)):
        previous = os.path.join(os.path.dirname(folder), other, name)
        if previous != target and os.path.isfile(previous) \
                and filecmp.cmp(previous, target, shallow=False):
            shutil.rmtree(folder, ignore_errors=True)
            return previous
    return target


@contextmanager
def progress(parent, label: str):
    """Aviso dentro de la propia ventana, sin otro hilo ni otra ventana.

    Entrega una función para informar el avance de la copia.
    """
    from PySide6.QtCore import QEventLoop, Qt
    from PySide6.QtWidgets import QApplication, QLabel

    note = QLabel(label, parent)
    note.setAlignment(Qt.AlignmentFlag.AlignCenter)
    note.setStyleSheet("background: rgba(0,0,0,215); color: white; font-size: 18px;")
    if parent is not None:
        note.setGeometry(parent.rect())
        note.show()
        note.raise_()

    def tick(done, total):
        note.setText(f"{label}\n{done * 100 // total} %" if total > 0
                     else f"{label}\n{done // 1_000_000} MB")
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    try:
        yield tick
    finally:
        note.hide()
        note.deleteLater()


def import_file(parent, path: str) -> str:
    """local_input mostrando el avance."""
    if not path.startswith("content:"):
        return path
    with progress(parent, "Importando…") as tick:
        return local_input(path, tick)


def local_output(path: str, default_name: str) -> str:
    """Ruta escribible donde generar el archivo antes de publicarlo."""
    if not path.startswith("content:"):
        return path
    return os.path.join(_storage("salida"), _display_name(path, default_name))


def publish(local_path: str, chosen: str, parent=None) -> None:
    """Lleva el archivo generado al destino elegido y borra el temporal."""
    if not chosen.startswith("content:"):
        return
    with progress(parent, "Guardando…") as tick:
        _copy(local_path, chosen, tick)
    shutil.rmtree(os.path.dirname(local_path), ignore_errors=True)


def preview_size(width: int, height: int) -> tuple:
    if PREVIEW_SCALE == 1.0:
        return width, height
    return (max(2, int(width * PREVIEW_SCALE) // 2 * 2),
            max(2, int(height * PREVIEW_SCALE) // 2 * 2))


def run_blocking(parent, label: str, task) -> None:
    """Ejecuta task en otro hilo con un aviso de espera."""

    from PySide6.QtCore import QEventLoop, Qt, QThread
    from PySide6.QtWidgets import QProgressDialog

    if hasattr(parent, "playback"):
        parent.playback.stop()
    errors = []

    class Worker(QThread):
        def run(self):
            try:
                task()
            except Exception as exc:      # se vuelve a lanzar en el hilo principal
                errors.append(exc)

    class Busy(QProgressDialog):
        def reject(self):                 # la tecla Atrás no lo cierra
            pass

    dialog = Busy(label, "", 0, 0, parent)
    dialog.setCancelButton(None)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setMinimumDuration(0)
    loop = QEventLoop()
    worker = Worker()
    worker.finished.connect(loop.quit)
    dialog.show()
    worker.start()
    loop.exec()
    worker.wait()
    dialog.hide()
    dialog.deleteLater()
    if errors:
        raise errors[0]


def tool_path(name: str):
    if IS_ANDROID:      # Android solo permite ejecutar binarios llamados lib*.so
        return os.path.join(native_lib_dir(), f"lib{name}_exec.so")
    return None


def install_interface(window) -> None:
    from mobile.ui import install_mobile
    install_mobile(window)


def show_window(window) -> None:
    if IS_ANDROID:
        window.showFullScreen()
    else:
        window.show()


def tick_interval(default_ms: int) -> int:
    return 33


def edge_width(default: float, width: float) -> float:
    return min(22.0, max(3.0, width / 4.0))


def export_error_detail(stderr: str, default: str) -> str:
    # El registro queda en una carpeta que no se puede abrir desde el teléfono.
    return stderr[-800:]

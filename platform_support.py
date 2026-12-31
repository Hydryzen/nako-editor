"""Diferencias entre escritorio y Android: binarios nativos y selector de archivos.

En escritorio todas las funciones conservan el comportamiento anterior.
"""
import os
import re
import uuid

IS_ANDROID = "ANDROID_ARGUMENT" in os.environ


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


def _copy(source: str, target: str) -> None:
    """Copia por bloques entre rutas y URIs content:// (QFile entiende ambas)."""
    from PySide6.QtCore import QFile, QIODevice

    reader, writer = QFile(source), QFile(target)
    if not reader.open(QIODevice.OpenModeFlag.ReadOnly):
        raise OSError(f"No se pudo leer: {source}")
    if not writer.open(QIODevice.OpenModeFlag.WriteOnly | QIODevice.OpenModeFlag.Truncate):
        raise OSError(f"No se pudo escribir: {target}")
    while True:
        block = reader.read(4 * 1024 * 1024)
        if block.isEmpty():
            break
        if writer.write(block) != block.size():
            raise OSError("Escritura incompleta (¿sin espacio?)")
    writer.close()
    reader.close()


def local_input(path: str) -> str:
    """FFmpeg no abre content://, así que se copia al almacenamiento de la app."""
    if not path.startswith("content:"):
        return path
    target = os.path.join(_storage("medios"), _display_name(path, "medio"))
    _copy(path, target)
    return target


def local_output(path: str, default_name: str) -> str:
    """Ruta escribible donde generar el archivo antes de publicarlo."""
    if not path.startswith("content:"):
        return path
    return os.path.join(_storage("salida"), _display_name(path, default_name))


def publish(local_path: str, chosen: str) -> None:
    """Lleva el archivo generado al destino elegido por el usuario."""
    if chosen.startswith("content:"):
        _copy(local_path, chosen)

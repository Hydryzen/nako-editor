"""APK mínimo: abre la interfaz Qt y comprueba que el engine carga en Android."""
import ctypes
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel


def check_engine():
    lines = []
    try:
        engine = ctypes.CDLL("libengine.so")
        engine.engine_init.restype = ctypes.c_int
        engine.engine_version.restype = ctypes.c_char_p
        engine.engine_ffmpeg_version.restype = ctypes.c_char_p
        engine.nako_player_create.restype = ctypes.c_void_p
        engine.nako_player_destroy.argtypes = [ctypes.c_void_p]
        lines.append(f"Engine cargado: init={engine.engine_init()}")
        lines.append(f"Version: {engine.engine_version().decode()}")
        lines.append(f"FFmpeg: {engine.engine_ffmpeg_version().decode()}")
        player = engine.nako_player_create()
        lines.append(f"Audio: {'OK' if player else 'FALLO'}")
        if player:
            engine.nako_player_destroy(player)
    except Exception as error:
        lines.append(f"ERROR: {error}")
    return "\n".join(lines)


app = QApplication(sys.argv)
report = check_engine()
print(report)
label = QLabel("Nako Editor - prueba Android\n\n" + report)
label.setAlignment(Qt.AlignmentFlag.AlignCenter)
label.setWordWrap(True)
label.showMaximized()
sys.exit(app.exec())

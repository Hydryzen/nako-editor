"""Punto de entrada en Android: prepara el entorno y arranca editor.py.

Si algo falla, el error se muestra en pantalla para poder mandar una captura.
"""
import os
import runpy
import subprocess
import sys
import traceback

# El editor está pensado para una ventana de escritorio: se reduce la escala.
os.environ.setdefault("QT_SCALE_FACTOR", os.environ.get("NAKO_SCALE", "0.6"))

import platform_support
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPlainTextEdit


def prepare_environment():
    if not platform_support.IS_ANDROID:
        return
    private = os.environ.get("ANDROID_PRIVATE", os.path.expanduser("~"))
    tmp = os.path.join(private, "tmp")
    os.makedirs(tmp, exist_ok=True)
    os.environ["HOME"] = private
    os.environ["TMPDIR"] = tmp
    # ffmpeg y ffprobe buscan aquí sus librerías.
    os.environ["LD_LIBRARY_PATH"] = platform_support.native_lib_dir()


def check_ffmpeg():
    from runtime_paths import ffmpeg_path, ffprobe_path

    for tool in (ffmpeg_path(), ffprobe_path()):
        subprocess.run([tool, "-version"], check=True, capture_output=True, timeout=30)


def show_slot_error(kind, value, trace):
    text = "".join(traceback.format_exception(kind, value, trace))
    print(text)
    if QApplication.instance():
        QMessageBox.critical(None, "Error", text[-1500:])


try:
    prepare_environment()
    check_ffmpeg()
    sys.excepthook = show_slot_error
    runpy.run_module("editor", run_name="__main__")
except Exception:
    error = traceback.format_exc()
    print(error)
    app = QApplication.instance() or QApplication(sys.argv)
    view = QPlainTextEdit("Nako Editor no pudo arrancar:\n\n" + error)
    view.setReadOnly(True)
    view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    view.showMaximized()
    app.exec()

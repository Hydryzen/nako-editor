"""Registro de bloqueos en el teléfono: en qué paso y en qué línea se quedó la app."""

import faulthandler
import os
import tempfile

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

FREEZE_SECONDS = 15
_path = None


def _file(name):
    return os.path.join(_path, name)


def step(text: str) -> None:
    """Anota el paso en curso; done() lo borra si todo termina bien."""
    if _path:
        with open(_file("paso.txt"), "a", encoding="utf-8") as out:
            out.write(text + "\n")


def done() -> None:
    if _path and os.path.exists(_file("paso.txt")):
        os.remove(_file("paso.txt"))


def _read(name):
    try:
        with open(_file(name), encoding="utf-8", errors="replace") as source:
            return source.read()
    except OSError:
        return ""


class _Watchdog(QObject):
    """Si el hilo principal deja de responder, faulthandler vuelca dónde está."""

    def __init__(self, parent):
        super().__init__(parent)
        self.trace = open(_file("bloqueo.txt"), "w", encoding="utf-8")
        self.timer = QTimer(self, interval=2000)
        self.timer.timeout.connect(self._beat)
        self.timer.start()
        QApplication.instance().applicationStateChanged.connect(lambda _state: self._beat())
        self._beat()

    def _beat(self):
        faulthandler.cancel_dump_traceback_later()
        # Si la app se recuperó, no era un bloqueo definitivo.
        self.trace.seek(0)
        self.trace.truncate()
        # En segundo plano Android detiene los temporizadores: no es un bloqueo.
        if QApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            faulthandler.dump_traceback_later(FREEZE_SECONDS, file=self.trace)


def start(window) -> None:
    """Muestra el informe del cierre anterior (si lo hubo) y empieza a vigilar."""
    global _path
    _path = os.environ.get("ANDROID_PRIVATE") or tempfile.gettempdir()
    report = "\n".join(filter(None, (_read("paso.txt"), _read("bloqueo.txt"))))
    done()
    window.watchdog = _Watchdog(window)
    if report:
        QTimer.singleShot(500, lambda: _show(window, report))


def _show(window, report):
    box = QMessageBox(window)
    box.setWindowTitle("La app se quedó trabada")
    box.setText("Toca «Copiar informe» y pégalo en el chat:\n\n" + report[:700])
    copy = box.addButton("Copiar informe", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Cerrar", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is copy:
        QApplication.clipboard().setText(report)

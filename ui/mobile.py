"""Adaptación táctil: botones más grandes, acciones sin teclado y gestos."""

import os

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication, QFrame, QGestureEvent, QMessageBox, QPinchGesture, QPushButton,
    QToolButton,
)

from timeline.items import TRACK_Y

LONG_PRESS_MS = 550
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"}

STYLE = """
QPushButton, QToolButton, QComboBox, QDoubleSpinBox, QSpinBox { min-height: 32px; font-size: 14px; }
QPushButton, QToolButton { padding-left: 10px; padding-right: 10px; }
QTabBar::tab { min-height: 32px; min-width: 80px; }
QScrollBar:vertical { width: 16px; }
QScrollBar:horizontal { height: 16px; }
QSlider::handle:horizontal { width: 24px; margin: -9px 0; border-radius: 12px; }
QSplitter::handle { width: 12px; height: 12px; }
QMenu::item { padding: 12px 28px; }
QCheckBox::indicator { width: 24px; height: 24px; }
"""


def add_to_timeline(window, path):
    """Añade un medio sin arrastrar: vídeo al final de la pista 1, audio en el cabezal."""
    timeline = window.timeline
    if os.path.splitext(path)[1].lower() in AUDIO_EXTENSIONS:
        start, y = timeline.cursor_x / timeline.pps, timeline.audio_base_y() + 4
    else:
        ends = [c.timeline_start + c.duration for c in window.project.clips
                if timeline.clip_track(c) == 0]
        start, y = max(ends, default=0.0), timeline.video_top() + 4
    mime = QMimeData()
    mime.setText(path)
    # Mismo camino que soltar con el ratón: colisiones, undo y preview incluidos.
    point = QPointF(timeline.mapFromScene(QPointF(start * timeline.pps, max(y, TRACK_Y))))
    event = QDropEvent(point, Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event.start_seconds = start
    timeline.dropEvent(event)


class TimelineGestures(QObject):
    """Pulsación larga = menú contextual; pellizco = zoom."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.timeline = timeline
        self.viewport = timeline.viewport()
        self.origin = QPoint()
        self.timer = QTimer(self, singleShot=True, interval=LONG_PRESS_MS)
        self.timer.timeout.connect(self._long_press)
        self.viewport.grabGesture(Qt.GestureType.PinchGesture)
        self.viewport.installEventFilter(self)

    def eventFilter(self, _obj, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
            self.timer.start()
        elif kind == QEvent.Type.MouseMove and self.timer.isActive():
            moved = (event.position().toPoint() - self.origin).manhattanLength()
            if moved > QApplication.startDragDistance() * 2:
                self.timer.stop()
        elif kind == QEvent.Type.MouseButtonRelease:
            self.timer.stop()
        elif kind == QEvent.Type.Gesture and isinstance(event, QGestureEvent):
            pinch = event.gesture(Qt.GestureType.PinchGesture)
            if isinstance(pinch, QPinchGesture):
                self.timer.stop()
                self.timeline.set_zoom(self.timeline.zoom * pinch.scaleFactor())
                return True
        return False

    def _long_press(self):
        local, spot = QPointF(self.origin), self.viewport.mapToGlobal(self.origin)
        # Cierra la pulsación antes de abrir el menú para no dejar un arrastre a medias.
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, local, QPointF(spot),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.viewport, release)
        menu = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, self.origin, spot)
        QApplication.sendEvent(self.viewport, menu)


def _timeline_buttons(window):
    toolbar = window.ui.timeline_container.findChild(QFrame, "timelineToolbar")
    toolbar.setFixedHeight(52)
    layout = toolbar.layout()
    position = next(i for i in range(layout.count()) if layout.itemAt(i).spacerItem())
    for label, action in (("Borrar", "delete_selected"), ("Copiar", "copy_selection"),
                          ("Cortar", "cut_selection"), ("Pegar", "paste_clipboard")):
        button = QPushButton(label)
        button.clicked.connect(lambda _=False, a=action: getattr(window.timeline, a)())
        layout.insertWidget(position, button)
        position += 1
    # En una pantalla pequeña sobran las etiquetas de ayuda de teclado.
    for name in ("editLabel", "shortcutHint"):
        label = toolbar.findChild(QObject, name)
        if label is not None:
            label.hide()


def _media_button(window):
    def add_selected():
        card = window.ui.selected_media
        if card is None:
            QMessageBox.information(window, "Sin selección", "Toca primero un medio.")
            return
        add_to_timeline(window, card.path)

    button = QPushButton("Añadir a la línea de tiempo")
    button.setObjectName("purple")
    button.clicked.connect(add_selected)
    panel = window.ui.media_scroll.parentWidget()
    panel.layout().addWidget(button)


def _compact_layout(window):
    ui = window.ui
    ui.top_bar.setFixedHeight(52)
    ui.rail.setFixedWidth(84)
    ui.drawer.setMinimumWidth(220)
    # Exportar ya está arriba y "Compartir" no tiene función. El resto de la fila
    # superior del reproductor sube a la barra principal para agrandar el preview.
    for button in ui.center_wrap.findChildren(QPushButton):
        if button.text().startswith(("Compartir", "Exportar")):
            button.hide()
    moved = [b for b in ui.center_wrap.findChildren(QToolButton) if b.objectName() == "cardButton"]
    moved += [ui.size_btn, window.workspace.view_button, ui.maximize_button]
    top = ui.top_bar.layout()
    for index, button in enumerate(moved, start=2):
        top.insertWidget(index, button)
    ui.center_layout.setContentsMargins(4, 4, 4, 4)
    ui.center_layout.setSpacing(4)

    def place_maximize():
        if window.workspace.maximized:
            ui.stage_tools.addWidget(ui.maximize_button)
        else:
            top.insertWidget(2 + moved.index(ui.maximize_button), ui.maximize_button)

    ui.maximize_button.clicked.connect(place_maximize)

    toggle = QPushButton("Propiedades")
    toggle.setCheckable(True)
    layout = ui.top_bar.layout()
    layout.insertWidget(layout.count() - 1, toggle)
    toggle.toggled.connect(lambda on: window.workspace.set_panel_visible("properties", on))

    def start_hidden():
        window.workspace.set_panel_visible("properties", False)
        window.workspace.set_panel_visible("drawer", True)

    # Después de que Workspace restaure la disposición guardada.
    QTimer.singleShot(100, start_hidden)


def install_mobile(window):
    window.centralWidget().setStyleSheet(STYLE)
    _compact_layout(window)
    _timeline_buttons(window)
    _media_button(window)
    window.timeline_gestures = TimelineGestures(window.timeline)

"""Interfaz móvil vertical: vista previa arriba, línea de tiempo en medio y
herramientas abajo. Reutiliza los controles del editor; el escritorio no cambia."""

import os

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor, QContextMenuEvent, QDropEvent, QFont, QKeySequence, QMouseEvent, QPainter,
    QPen, QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSlider, QApplication, QFrame, QGestureEvent, QGraphicsView, QHBoxLayout,
    QFileDialog, QMenu, QMessageBox, QPinchGesture, QPushButton, QScrollArea, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)

import platform_support
from mobile import diagnostics
from timeline.items import TRACK_Y, AudioBlockItem, ClipItem
from timeline.timeline import RULER_H
from ui.button_styles import theme_color

LONG_PRESS_MS = 550
MEDIA_FILTER = ("Medios (*.mp4 *.mov *.mkv *.avi *.jpg *.jpeg *.png "
                "*.mp3 *.wav *.aac *.m4a *.flac *.ogg)")
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"}

STYLE = """
QPushButton, QToolButton, QComboBox, QDoubleSpinBox, QSpinBox { min-height: 34px; font-size: 14px; }
QPushButton, QToolButton { padding-left: 10px; padding-right: 10px; }
QTabBar::tab { min-height: 32px; min-width: 80px; }
QScrollBar:vertical { width: 8px; }
QScrollBar:horizontal { height: 8px; }
QSlider::handle:horizontal { width: 24px; margin: -9px 0; border-radius: 12px; }
QMenu::item { padding: 14px 32px; }
QCheckBox::indicator { width: 24px; height: 24px; }
QFrame#mobileBar { background: #0d0d10; }
QScrollArea#mobileTools, QScrollArea#mobileTools > QWidget > QWidget { background: #0d0d10; border: none; }
QPushButton#mobileAdd { background: #ffffff; color: #111111; font-size: 26px; border-radius: 10px; padding: 0; }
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


class ToolButton(QAbstractButton):
    """Icono dibujado y etiqueta debajo (no depende de las fuentes del teléfono)."""

    def __init__(self, kind, label, slot):
        super().__init__()
        self.kind = kind
        self.setText(label)
        self.setFixedSize(78, 68)
        self.clicked.connect(lambda _=False: slot())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = theme_color("accent", "#00D9EE") if self.isDown() else QColor("#f2f2f2")
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.save()
        painter.translate(self.width() / 2, 24)
        _draw(painter, self.kind)
        painter.restore()
        font = QFont()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(QRectF(0, 44, self.width(), 20), Qt.AlignmentFlag.AlignCenter, self.text())


def _draw(p, kind):
    def line(*c):
        p.drawLine(QPointF(c[0], c[1]), QPointF(c[2], c[3]))

    def box(x, y, w, h, r=2):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def circle(x, y, r):
        p.drawEllipse(QPointF(x, y), r, r)

    if kind == "media":
        box(-12, -9, 24, 18); line(-3, -4, 5, 0); line(5, 0, -3, 4); line(-3, 4, -3, -4)
    elif kind == "text":
        line(-9, -9, 9, -9); line(0, -9, 0, 10)
    elif kind == "transition":
        for s in (-1, 1):
            line(s * 12, -8, s * 2, 0); line(s * 2, 0, s * 12, 8); line(s * 12, 8, s * 12, -8)
    elif kind == "effects":
        for c in ((0, -11, 0, 11), (-11, 0, 11, 0), (-6, -6, 6, 6), (-6, 6, 6, -6)):
            line(*c)
    elif kind == "adjust":
        for y, x in ((-7, -4), (0, 5), (7, -2)):
            line(-12, y, 12, y); circle(x, y, 2.5)
    elif kind == "split":
        line(0, -12, 0, 12); box(-13, -7, 9, 14); box(4, -7, 9, 14)
    elif kind == "delete":
        line(-10, -7, 10, -7); line(-4, -11, 4, -11); box(-7, -7, 14, 18)
        line(-2, -2, -2, 6); line(2, -2, 2, 6)
    elif kind == "copy":
        box(-9, -10, 13, 15); box(-3, -5, 13, 15)
    elif kind == "cut":
        circle(-6, 7, 4); circle(6, 7, 4); line(-4, 4, 7, -11); line(4, 4, -7, -11)
    elif kind == "paste":
        box(-9, -9, 18, 20); box(-4, -12, 8, 5); line(-4, 0, 4, 0); line(-4, 5, 4, 5)
    elif kind in ("add_track", "remove_track"):
        box(-12, -9, 24, 7); box(-12, 3, 15, 7); line(6, 6.5, 13, 6.5)
        if kind == "add_track":
            line(9.5, 3, 9.5, 10)
    elif kind == "fit":
        for sx in (-1, 1):
            for sy in (-1, 1):
                line(sx * 11, sy * 9, sx * 5, sy * 9); line(sx * 11, sy * 9, sx * 11, sy * 3)


class TouchScroll(QObject):
    """Arrastrar el dedo desplaza el panel; un toque sigue siendo un clic.

    Propio en lugar de QScroller, que retiene la pulsación y puede perder toques.
    """

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.start = self.last = None
        self.dragging = self.cancelling = False
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                        QEvent.Type.MouseButtonRelease) or self.cancelling:
            return False
        # Los deslizadores se arrastran ellos mismos.
        if not isinstance(obj, QWidget) or isinstance(obj, QAbstractSlider) \
                or not (obj is self.area.viewport() or self.area.viewport().isAncestorOf(obj)):
            return False
        point = event.globalPosition().toPoint()
        if kind == QEvent.Type.MouseButtonPress:
            self.start = self.last = point
            self.dragging = False
        elif kind == QEvent.Type.MouseMove:
            if self.start is None or not event.buttons() & Qt.MouseButton.LeftButton:
                return False
            if (point - self.start).manhattanLength() > QApplication.startDragDistance():
                self.dragging = True
            if not self.dragging:
                return False
            delta, self.last = point - self.last, point
            for bar, step in ((self.area.horizontalScrollBar(), delta.x()),
                              (self.area.verticalScrollBar(), delta.y())):
                bar.setValue(bar.value() - step)
            return True
        else:
            dragged, self.dragging, self.start = self.dragging, False, None
            if dragged:
                # Se suelta fuera del control: se cierra la pulsación sin hacer clic.
                away = QPointF(-10000, -10000)
                self.cancelling = True
                QApplication.sendEvent(obj, QMouseEvent(
                    QEvent.Type.MouseButtonRelease, away, away, Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
                self.cancelling = False
                return True
        return False


class TimelineGestures(QObject):
    """Deslizar = desplazar; pulsación larga = menú contextual; pellizco = zoom."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.timeline = timeline
        self.viewport = timeline.viewport()
        self.origin = QPoint()
        self.last = QPoint()
        self.panning = False
        self.moved = False
        self.timer = QTimer(self, singleShot=True, interval=LONG_PRESS_MS)
        self.timer.timeout.connect(self._long_press)
        self.viewport.grabGesture(Qt.GestureType.PinchGesture)
        self.viewport.installEventFilter(self)

    def _empty(self, point):
        view = self.timeline
        pos = view.mapToScene(point)
        if pos.y() < RULER_H or abs(pos.x() - view.cursor_x) <= 8:
            return False
        item = view.itemAt(point)
        return item is None or item in (view.snap_line, view.snap_hline)

    def eventFilter(self, _obj, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.origin = self.last = event.position().toPoint()
            self.moved = False
            self.panning = self._empty(self.origin)
            if self.panning:
                self.timeline.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.timer.start()
        elif kind == QEvent.Type.MouseMove:
            point = event.position().toPoint()
            if (point - self.origin).manhattanLength() > QApplication.startDragDistance() * 2:
                self.moved = True
                self.timer.stop()
            if self.panning and event.buttons() & Qt.MouseButton.LeftButton:
                if self.moved:
                    delta = point - self.last
                    self.last = point
                    for bar, step in ((self.timeline.horizontalScrollBar(), delta.x()),
                                      (self.timeline.verticalScrollBar(), delta.y())):
                        bar.setValue(bar.value() - step)
                return True
        elif kind == QEvent.Type.MouseButtonRelease:
            self.timer.stop()
            if self.panning:
                self.panning = False
                self.timeline.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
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


class MobileShell(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        ui = window.ui
        central = window.centralWidget()
        central.setStyleSheet(STYLE)
        # Se ocultan (no se destruyen): el editor sigue usando sus controles.
        ui.top_bar.hide()
        ui.main_splitter.hide()
        root = central.layout()

        root.addWidget(self._top_bar())
        ui.preview.setMinimumSize(160, 120)
        root.addWidget(ui.preview, 3)
        root.addWidget(self._transport())

        ui.timeline_container.setMinimumHeight(220)
        ui.timeline_container.findChild(QFrame, "timelineToolbar").hide()
        root.addWidget(ui.timeline_container, 2)
        root.addWidget(self._sheet(), 3)
        root.addWidget(self._tool_bar())

        self.add_button = QPushButton("+", window.timeline)
        self.add_button.setObjectName("mobileAdd")
        self.add_button.setFixedSize(52, 52)
        self.add_button.clicked.connect(lambda _=False: self.import_media())
        window.timeline.installEventFilter(self)
        self._place_add_button()

        self._prepare_panels()
        window.timeline_gestures = TimelineGestures(window.timeline)
        self.back = QShortcut(QKeySequence(Qt.Key.Key_Back), window)
        self.back.activated.connect(self.close_sheet)
        self.close_sheet()

    # ---------------------------------------------------------------- zonas

    def _top_bar(self):
        bar = QFrame(objectName="mobileBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 6, 8, 6)
        menu_button = QPushButton("Proyecto  ▾")
        menu = QMenu(menu_button)
        menu.addAction("Nuevo", self.window.new_project)
        menu.addAction("Abrir…", self.window.load_project)
        menu.addAction("Guardar…", self.window.save_project)
        menu.addAction("Apariencia…", self.window.ui._open_appearance_dialog)
        menu_button.clicked.connect(
            lambda _=False: menu.popup(menu_button.mapToGlobal(menu_button.rect().bottomLeft())))
        layout.addWidget(menu_button)
        layout.addStretch()
        layout.addWidget(self.window.ui.size_btn)
        export = QPushButton("Exportar", objectName="exportBtn")
        export.clicked.connect(lambda _=False: self.window.export_video())
        layout.addWidget(export)
        return bar

    def _transport(self):
        bar = QFrame(objectName="mobileBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 4, 10, 4)
        ui = self.window.ui
        ui.time_label.setMinimumWidth(150)
        layout.addWidget(ui.time_label)
        layout.addStretch()
        layout.addWidget(ui.play_btn)
        layout.addStretch()
        for text, action in (("↶", "undo"), ("↷", "redo")):
            button = QToolButton(objectName="cardButton")
            button.setText(text)
            button.setMinimumWidth(69)
            button.clicked.connect(lambda _=False, a=action: getattr(self.window.history, a)())
            layout.addWidget(button)
        return bar

    def _sheet(self):
        self.sheet = QFrame(objectName="mobileBar")
        layout = QVBoxLayout(self.sheet)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        done = QPushButton("✓  Listo")
        done.setStyleSheet("min-height: 24px; margin: 2px 6px;")
        done.clicked.connect(lambda _=False: self.close_sheet())
        layout.addWidget(done, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.window.ui.drawer, 1)
        layout.addWidget(self.window.ui.right_rail, 1)
        return self.sheet

    def _tool_bar(self):
        timeline = self.window.timeline
        tools = (
            ("media", "Medios", lambda: self.open_section("media")),
            ("text", "Texto", lambda: self.open_section("text")),
            ("effects", "Efectos", lambda: self.open_section("effects")),
            ("transition", "Transición", lambda: self.open_section("transitions")),
            ("adjust", "Ajustes", lambda: self.open_section("properties")),
            ("split", "Dividir", self.window.split_selected_clip),
            ("delete", "Borrar", timeline.delete_selected),
            ("copy", "Copiar", timeline.copy_selection),
            ("cut", "Cortar", timeline.cut_selection),
            ("paste", "Pegar", timeline.paste_clipboard),
            ("add_track", "Más pista", self.window.add_audio_track),
            ("remove_track", "Menos pista", self.window.remove_audio_track),
            ("fit", "Ver todo", timeline.zoom_fit),
        )
        strip = QWidget()
        row = QHBoxLayout(strip)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(2)
        for kind, label, slot in tools:
            row.addWidget(ToolButton(kind, label, slot))
        area = QScrollArea(objectName="mobileTools")
        area.setWidget(strip)
        area.setFixedHeight(78)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        TouchScroll(area)
        return area

    def _prepare_panels(self):
        window, ui = self.window, self.window.ui
        ui.drawer.setMinimumWidth(0)
        ui.right_rail.setMinimumWidth(0)
        tabs = ui.right_rail.findChild(QTabWidget)
        tabs.tabBar().hide()

        # Sin esto Qt rellena la cuadrícula con el gris claro del sistema.
        ui.media_scroll.widget().setAutoFillBackground(False)
        ui.media_scroll.viewport().setAutoFillBackground(False)
        ui.media_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        add = QPushButton("Añadir a la línea de tiempo", objectName="purple")
        add.clicked.connect(lambda _=False: self._add_selected())
        ui.media_scroll.parentWidget().layout().addWidget(add)
        # En el teléfono no hay ratón: sobran la casilla vacía y la ruta manual.
        media_page = ui.media_scroll.parentWidget()
        for button in media_page.findChildren(QPushButton):
            if button.text() == "▾":
                button.hide()
            elif button.objectName() == "importBtn":
                button.clicked.disconnect()
                button.clicked.connect(lambda _=False: self.import_media())
        from PySide6.QtWidgets import QCheckBox, QLabel
        for box in media_page.findChildren(QCheckBox):
            box.hide()
        for label in ui.stack.findChildren(QLabel, "developmentLabel"):
            label.hide()
        for label in ui.stack.findChildren(QLabel):
            if label.text().startswith("Se crea en la posición"):
                label.setText("Se crea en la posición del cabezal.\nToca dos veces el texto "
                              "en la vista previa para editarlo.")
        for label in ui.stack.findChildren(QLabel, "transitionHint"):
            label.setText("Selecciona un clip, elige una transición y toca «Aplicar».")

        # Un toque aplica el efecto (en escritorio es doble clic o arrastrar).
        for _section, grid in window.effects_panel.sections:
            grid.setDragEnabled(False)
            grid.itemDoubleClicked.disconnect()
            grid.itemClicked.connect(
                lambda item: self._apply_effect(item.data(Qt.ItemDataRole.UserRole)))
        for label in window.effects_panel.findChildren(QLabel, "effectTarget"):
            label.setText("Toca un efecto para aplicarlo al clip seleccionado.")

        for area in ui.drawer.findChildren(QScrollArea) + ui.right_rail.findChildren(QScrollArea):
            if area.objectName() == "transitionScroll":
                area.setMinimumHeight(80)
            TouchScroll(area)

    # ------------------------------------------------------------- acciones

    def _has_selection(self):
        return any(isinstance(i, (ClipItem, AudioBlockItem))
                   for i in self.window.timeline.scene.selectedItems())

    def _select_at_playhead(self):
        """Sin selección, los paneles actúan sobre el clip que está bajo el cabezal."""
        if self._has_selection():
            return
        timeline = self.window.timeline
        sec = timeline.cursor_x / timeline.pps
        for clip in self.window.project.clips:
            if clip.timeline_start <= sec <= clip.timeline_start + clip.duration:
                item = timeline._items_by_clip_id.get(clip.id)
                if item is not None:
                    item.setSelected(True)
                    return

    def open_section(self, name):
        ui = self.window.ui
        if name in ("effects", "transitions", "properties"):
            self._select_at_playhead()
        properties = name == "properties"
        if not properties:
            ui.select_rail(name)
        ui.drawer.setVisible(not properties)
        ui.right_rail.setVisible(properties)
        ui.timeline_container.hide()
        self.sheet.show()
        self.back.setEnabled(True)

    def close_sheet(self):
        self.sheet.hide()
        self.window.ui.timeline_container.show()
        self.back.setEnabled(False)

    def import_media(self):
        """Importa y coloca en la línea de tiempo lo que se acaba de elegir."""
        window = self.window
        paths, _ = QFileDialog.getOpenFileNames(window, "Importar medios", "", MEDIA_FILTER)
        for path in paths:
            diagnostics.step("1. copiando el archivo")
            try:
                path = platform_support.import_file(window, path)
            except OSError as exc:
                diagnostics.done()
                QMessageBox.warning(window, "No se pudo importar", str(exc))
                continue
            if path in window.media_files:
                continue
            diagnostics.step("2. analizando y creando la miniatura: " + os.path.basename(path))
            window._add_path(path)
            if path in window.media_files:
                diagnostics.step("3. añadiendo a la línea de tiempo y vista previa")
                add_to_timeline(window, path)
        # La vista previa y la onda terminan después: se da por bueno a los 10 s.
        QTimer.singleShot(10000, diagnostics.done)

    def _add_selected(self):
        card = self.window.ui.selected_media
        if card is None:
            QMessageBox.information(self.window, "Sin selección", "Toca primero un medio.")
            return
        add_to_timeline(self.window, card.path)
        self.close_sheet()

    def _apply_effect(self, effect_id):
        self._select_at_playhead()
        if not self._has_selection():
            QMessageBox.information(self.window, "Sin clip",
                                    "Selecciona primero un clip en la línea de tiempo.")
            return
        self.window.effects_panel.apply_effect(effect_id)

    # ---------------------------------------------------------- botón «+»

    def _place_add_button(self):
        timeline = self.window.timeline
        self.add_button.move(timeline.width() - 62, max(0, timeline.height() - 68))
        self.add_button.raise_()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._place_add_button()
        return False


def install_mobile(window):
    window.mobile = MobileShell(window)
    diagnostics.start(window)

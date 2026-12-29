"""Disposición del espacio de trabajo: paneles redimensionables, ocultables y
vista previa ampliada. La disposición se recuerda entre sesiones."""

from PySide6.QtCore import QEvent, QObject, QSettings, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QMenu, QPushButton

DRAWER_WIDTH, PROPERTIES_WIDTH = 250, 270


class Workspace(QObject):
    def __init__(self, window, settings=None):
        super().__init__(window)
        self.window = window
        self.ui = window.ui
        self.settings = settings or QSettings("Nako", "NakoEditor")
        self.maximized = False
        self._visible_before = None

        ui = self.ui
        self.view_button = QPushButton("Vista  ▾")
        self.view_button.clicked.connect(self._show_menu)
        ui.stage_tools.addWidget(self.view_button)
        ui.maximize_button.clicked.connect(self.toggle_preview)

        self.toggle_shortcut = QShortcut(QKeySequence("F11"), window)
        self.toggle_shortcut.activated.connect(self.toggle_preview)
        self.escape_shortcut = QShortcut(QKeySequence("Esc"), window)
        self.escape_shortcut.setEnabled(False)          # Esc solo con la vista ampliada
        self.escape_shortcut.activated.connect(self.toggle_preview)

        for button in ui.rail_buttons.values():
            button.installEventFilter(self)

        app = QApplication.instance()
        app.aboutToQuit.connect(self.save)
        QTimer.singleShot(0, self.restore)

    # ------------------------------------------------------------- paneles

    def _panels(self):
        return {"drawer": self.ui.drawer, "properties": self.ui.right_rail,
                "timeline": self.ui.timeline_full_wrap}

    def set_panel_visible(self, name, visible):
        self._panels()[name].setVisible(visible)

    def panel_visible(self, name):
        return not self._panels()[name].isHidden()

    def eventFilter(self, button, event):
        """Un segundo clic sobre la sección activa pliega el panel izquierdo."""
        if event.type() == QEvent.Type.MouseButtonPress:
            self.set_panel_visible(
                "drawer", not (button.isChecked() and self.panel_visible("drawer")))
        return False

    def toggle_preview(self):
        ui = self.ui
        chrome = [ui.top_bar, ui.rail, *self._panels().values()]
        if not self.maximized:
            self._visible_before = [not w.isHidden() for w in chrome]
            for widget in chrome:
                widget.hide()
        else:
            for widget, visible in zip(chrome, self._visible_before):
                widget.setVisible(visible)
        self.maximized = not self.maximized
        self.escape_shortcut.setEnabled(self.maximized)
        ui.maximize_button.setText("Salir" if self.maximized else "⛶")

    def _show_menu(self):
        menu = QMenu(self.view_button)
        for name, label in (("drawer", "Panel de herramientas"), ("properties", "Propiedades"),
                            ("timeline", "Línea de tiempo")):
            action = QAction(label, menu)
            action.setCheckable(True)
            action.setChecked(self.panel_visible(name))
            action.toggled.connect(lambda on, n=name: self.set_panel_visible(n, on))
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction("Vista previa ampliada\tF11", self.toggle_preview)
        menu.addAction("Restablecer disposición", self.reset)
        menu.exec(self.view_button.mapToGlobal(self.view_button.rect().bottomLeft()))

    # -------------------------------------------------------- disposición

    def reset(self):
        if self.maximized:
            self.toggle_preview()
        for name in self._panels():
            self.set_panel_visible(name, True)
        across = self.ui.workspace_splitter.width()
        self.ui.workspace_splitter.setSizes(
            [DRAWER_WIDTH, max(360, across - DRAWER_WIDTH - PROPERTIES_WIDTH), PROPERTIES_WIDTH])
        down = max(400, self.ui.main_splitter.height())
        self.ui.main_splitter.setSizes([int(down * 0.64), int(down * 0.36)])

    def save(self):
        if self.maximized:
            self.toggle_preview()
        try:
            self.settings.setValue("layout/main", self.ui.main_splitter.saveState())
            self.settings.setValue("layout/workspace", self.ui.workspace_splitter.saveState())
            for name in self._panels():
                self.settings.setValue(f"layout/{name}", int(self.panel_visible(name)))
        except RuntimeError:            # ventana ya destruida
            pass

    def restore(self):
        self.reset()
        main = self.settings.value("layout/main")
        across = self.settings.value("layout/workspace")
        if main is not None:
            self.ui.main_splitter.restoreState(main)
        if across is not None:
            self.ui.workspace_splitter.restoreState(across)
        for name in self._panels():
            self.set_panel_visible(name, bool(int(self.settings.value(f"layout/{name}", 1))))


def install_workspace(window, settings=None):
    window.workspace = Workspace(window, settings)
    return window.workspace

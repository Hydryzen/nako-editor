import json
import os
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QComboBox, QGridLayout, QColorDialog,
    QInputDialog, QDialogButtonBox
)

DEFAULT_THEME = {
    "name": "Nako Neon",
    "background": "#17191C",
    "panel": "#202328",
    "panel_alt": "#191C20",
    "surface": "#292E34",
    "surface_hover": "#123038",
    "selected": "#12383F",
    "selection": "#07505A",
    "text": "#DCE5E8",
    "text_muted": "#84969E",
    "text_disabled": "#68747B",
    "border": "#414B54",
    "border_subtle": "#303A42",
    "accent": "#00D9EE",
    "accent_hover": "#66F7FF",
    "accent_dark": "#00A8B8",
    "accent_text": "#101719",
    "tooltip_background": "#202A30",
    "play_background": "#FFFFFF",
    "play_foreground": "#121020",
}

PRESETS = {
    "Nako Neon": DEFAULT_THEME,
    "Dark": {
        **DEFAULT_THEME, "name": "Dark",
        "background": "#151515", "panel": "#202020",
        "panel_alt": "#191919", "surface": "#303030",
        "surface_hover": "#3A3A3A", "selected": "#383838",
        "selection": "#505050", "text": "#EEEEEE",
        "text_muted": "#AAAAAA", "text_disabled": "#777777",
        "border": "#555555", "border_subtle": "#404040",
        "accent": "#B0B0B0", "accent_hover": "#FFFFFF",
        "accent_dark": "#888888", "accent_text": "#111111",
        "tooltip_background": "#292929",
    },
    "Light": {
        **DEFAULT_THEME, "name": "Light",
        "background": "#F0F2F5", "panel": "#FFFFFF",
        "panel_alt": "#E8EBEF", "surface": "#E1E5EA",
        "surface_hover": "#D5E3F0", "selected": "#D5E8F5",
        "selection": "#A9CDE8", "text": "#202630",
        "text_muted": "#596675", "text_disabled": "#929BA5",
        "border": "#B8C1CA", "border_subtle": "#CCD3DA",
        "accent": "#1677C8", "accent_hover": "#3699E8",
        "accent_dark": "#105F9F", "accent_text": "#FFFFFF",
        "tooltip_background": "#FFFFFF",
        "play_background": "#202630", "play_foreground": "#FFFFFF",
    },
    "Purple": {
        **DEFAULT_THEME, "name": "Purple",
        "background": "#171421", "panel": "#211D30",
        "panel_alt": "#1C1928", "surface": "#302A42",
        "surface_hover": "#3A3152", "selected": "#392D58",
        "selection": "#59427D", "text": "#E8E1F2",
        "text_muted": "#B9ACD0", "text_disabled": "#81758F",
        "border": "#514663", "border_subtle": "#393247",
        "accent": "#B58CFF", "accent_hover": "#D0B5FF",
        "accent_dark": "#9065D8", "accent_text": "#171020",
        "tooltip_background": "#29223A",
    },
}

QSS_COLOR_ROLES = {
    "#17191C": "background",
    "#202328": "panel",
    "#191C20": "panel_alt",
    "#292E34": "surface",
    "#252A30": "surface",
    "#123038": "surface_hover",
    "#12383F": "selected",
    "#07505A": "selection",
    "#DCE5E8": "text",
    "#84969E": "text_muted",
    "#68747B": "text_disabled",
    "#414B54": "border",
    "#303A42": "border_subtle",
    "#35414A": "border_subtle",
    "#52616B": "border",
    "#00D9EE": "accent",
    "#00E5F5": "accent",
    "#66F7FF": "accent_hover",
    "#00A8B8": "accent_dark",
    "#FFFFFF": "accent_hover",
    "#ffffff": "accent_hover",
    "#101719": "accent_text",
    "#101418": "accent_text",
    "#202D32": "panel",
    "#202A30": "tooltip_background",
    "#46535C": "border",
    "#087F8C": "accent_dark",
    "#16454D": "selected",
    "#EFFFFF": "accent_hover",
    "#1e1a33": "panel_alt",
    "#2e2950": "border_subtle",
    "#8f89ad": "text_muted",
    "#6d688a": "text_muted",
    "#b9b4d0": "text",
    "#8f89aa": "text_muted",
    "#a9a3c2": "text_muted",
    "#29243e": "surface",
    "#403958": "border",
    "#121020": "play_foreground",
}

class ThemeManager:
    def __init__(self, window):
        self.window = window
        self.qss_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "styles.qss"
        )
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        self.config_dir = os.path.join(appdata, "NakoEditor")
        self.config_path = os.path.join(self.config_dir, "themes.json")
        self.custom_themes = {}
        self.current = deepcopy(DEFAULT_THEME)
        self._load()
        self._base_qss = self._read_qss()

        app = QApplication.instance()
        if app is not None:
            app.setProperty("nako_theme", dict(self.current))

    def _read_qss(self):
        try:
            with open(self.qss_path, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def _load(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.custom_themes = data.get("custom_themes", {})
            selected = data.get("active_theme", "Nako Neon")
            if selected in PRESETS:
                self.current = deepcopy(PRESETS[selected])
            elif selected in self.custom_themes:
                self.current = deepcopy(self.custom_themes[selected])
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        os.makedirs(self.config_dir, exist_ok=True)
        data = {
            "active_theme": self.current.get("name", "Nako Neon"),
            "custom_themes": self.custom_themes,
        }
        temp_path = self.config_path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp_path, self.config_path)

    def stylesheet(self):
        qss = self._base_qss
        for old, role in QSS_COLOR_ROLES.items():
            qss = qss.replace(old, self.current.get(role, DEFAULT_THEME[role]))

        qss += (
            "\nQToolButton#appearanceButton { background: transparent; "
            "border: 1px solid transparent; color: " + self.current["text_muted"] +
            "; font-size: 18px; padding: 0px; }"
            "\nQToolButton#appearanceButton:hover { background: " +
            self.current["surface_hover"] + "; border: 1px solid " +
            self.current["accent_dark"] + "; color: " +
            self.current["accent_hover"] + "; border-radius: 5px; }"
        )
        return qss

    def apply(self, theme, persist=True):
        merged = deepcopy(DEFAULT_THEME)
        merged.update(theme)
        self.current = merged

        app = QApplication.instance()
        if app is not None:
            app.setProperty("nako_theme", dict(self.current))

        self.window.setStyleSheet(self.stylesheet())

        for widget in self.window.findChildren(QWidget):
            apply_theme = getattr(widget, 'apply_theme', None)
            if callable(apply_theme):
                apply_theme()
            widget.update()

        if persist:
            self._save()

    def select(self, name):
        if name in PRESETS:
            self.apply(PRESETS[name])
        elif name in self.custom_themes:
            self.apply(self.custom_themes[name])

    def save_custom(self, name):
        name = name.strip()
        if not name:
            return False
        theme = deepcopy(self.current)
        theme["name"] = name
        self.custom_themes[name] = theme
        self.current = theme
        self._save()
        return True

    def reset(self):
        self.apply(DEFAULT_THEME)


class ThemeDialog(QDialog):
    COLOR_FIELDS = [
        ("Fondo principal", "background"),
        ("Paneles", "panel"),
        ("Paneles secundarios", "panel_alt"),
        ("Superficies y controles", "surface"),
        ("Hover", "surface_hover"),
        ("Selección", "selected"),
        ("Selección de texto", "selection"),
        ("Texto", "text"),
        ("Texto secundario", "text_muted"),
        ("Texto deshabilitado", "text_disabled"),
        ("Bordes", "border"),
        ("Bordes sutiles", "border_subtle"),
        ("Acento principal", "accent"),
        ("Acento resaltado", "accent_hover"),
        ("Acento oscuro", "accent_dark"),
        ("Texto sobre acento", "accent_text"),
        ("Fondo de tooltips", "tooltip_background"),
        ("Fondo botón reproducir", "play_background"),
        ("Icono botón reproducir", "play_foreground"),
    ]

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("Personalizar apariencia")
        self.setMinimumWidth(520)
        self._working = deepcopy(manager.current)

        root = QVBoxLayout(self)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Tema"))

        self.preset = QComboBox()
        self.preset.addItems(list(PRESETS.keys()))
        self.preset.addItems(sorted(manager.custom_themes.keys()))
        self.preset.currentTextChanged.connect(self._load_preset)
        preset_row.addWidget(self.preset, 1)
        root.addLayout(preset_row)

        grid = QGridLayout()
        self.color_buttons = {}

        for index, (label, key) in enumerate(self.COLOR_FIELDS):
            row, col = divmod(index, 2)
            cell = QHBoxLayout()
            cell.addWidget(QLabel(label), 1)

            button = QPushButton(self._working[key])
            button.setMinimumWidth(105)
            button.clicked.connect(
                lambda checked=False, k=key: self._choose_color(k)
            )
            self.color_buttons[key] = button
            cell.addWidget(button)
            grid.addLayout(cell, row, col)

        root.addLayout(grid)

        actions = QHBoxLayout()
        save = QPushButton("Guardar tema como...")
        save.clicked.connect(self._save_custom)
        reset = QPushButton("Restablecer")
        reset.clicked.connect(self._reset)
        actions.addWidget(save)
        actions.addWidget(reset)
        actions.addStretch()
        root.addLayout(actions)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._refresh_buttons()
        self.preset.setCurrentText(self._working.get("name", "Nako Neon"))
        self._apply_working()

    def _refresh_buttons(self):
        for key, button in self.color_buttons.items():
            color = QColor(self._working[key])
            foreground = "#000000" if color.lightness() > 145 else "#FFFFFF"
            button.setText(self._working[key])
            button.setStyleSheet(
                f"background: {self._working[key]}; color: {foreground};"
            )

    def _load_preset(self, name):
        if name in PRESETS:
            self._working = deepcopy(PRESETS[name])
        elif name in self.manager.custom_themes:
            self._working = deepcopy(self.manager.custom_themes[name])
        else:
            return
        self._refresh_buttons()
        self._apply_working()

    def _choose_color(self, key):
        color = QColorDialog.getColor(
            QColor(self._working[key]), self, "Elegir color"
        )
        if color.isValid():
            self._working[key] = color.name().upper()
            self._refresh_buttons()
            self._apply_working()

    def _apply_working(self):
        self.manager.apply(self._working, persist=False)

    def _save_custom(self):
        name, ok = QInputDialog.getText(
            self, "Guardar tema", "Nombre del tema:"
        )
        if ok and name.strip():
            self._working["name"] = name.strip()
            self.manager.current = deepcopy(self._working)
            self.manager.save_custom(name)
            self.manager.apply(self._working)
            if self.preset.findText(name) < 0:
                self.preset.addItem(name)
            self.preset.setCurrentText(name)

    def _reset(self):
        self._working = deepcopy(DEFAULT_THEME)
        self.preset.setCurrentText("Nako Neon")
        self._refresh_buttons()
        self._apply_working()

    def closeEvent(self, event):
        self.manager.apply(self._working)
        super().closeEvent(event)

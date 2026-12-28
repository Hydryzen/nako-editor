"""Pestaña «Efectos»: catálogo, efectos aplicados y propiedades.

No guarda estado propio de efectos: todo se lee y escribe en `clip.effects`,
dentro de una transacción del historial global.
"""

import numpy as np
from PySide6.QtCore import QByteArray, QEvent, QMimeData, QObject, QSize, Qt
from PySide6.QtGui import QDrag, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget,
)

from effects import registry
from effects import stack
from effects.preview import process_qimage
from timeline.items import ClipItem

EFFECT_MIME = "application/x-nako-effect"


def _sample_image(width=64, height=40) -> QImage:
    """Muestra con degradados de color y bordes para ilustrar cada efecto."""
    x = np.linspace(0, 1, width)[None, :].repeat(height, 0)
    y = np.linspace(0, 1, height)[:, None].repeat(width, 1)
    rgba = np.full((height, width, 4), 255, dtype=np.uint8)
    rgba[:, :, 0] = (60 + 180 * x).astype(np.uint8)
    rgba[:, :, 1] = (80 + 120 * y).astype(np.uint8)
    rgba[:, :, 2] = (220 - 170 * x).astype(np.uint8)
    rgba[height // 3: 2 * height // 3, width // 3: 2 * width // 3, :3] = (235, 200, 160)
    return QImage(rgba.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def _demo_instance(definition) -> dict:
    """Valores visibles para la miniatura (los por defecto de un ajuste son neutros)."""
    instance = stack.new_instance(definition.id)
    if definition.category != registry.FILTER_CATEGORY:
        p = definition.params[0]
        instance["params"][p.key] = p.default + (p.maximum - p.default) * 0.45
    return instance


class _Catalog(QListWidget):
    def startDrag(self, _actions):
        item = self.currentItem()
        if item is None:
            return
        mime = QMimeData()
        mime.setData(EFFECT_MIME, QByteArray(item.data(Qt.ItemDataRole.UserRole).encode("utf-8")))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(self.iconSize()))
        drag.exec(Qt.DropAction.CopyAction)


class EffectsPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._selected_effect = None       # id de la instancia en edición
        self._sliding = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("effectsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(6)
        scroll.setWidget(body)

        self.search = QLineEdit()
        self.search.setObjectName("effectSearch")
        self.search.setPlaceholderText("Buscar efectos…")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.category = QComboBox()
        self.category.addItems(("Todas",) + registry.CATEGORIES)
        layout.addWidget(self.category)

        self.catalog = _Catalog()
        self.catalog.setObjectName("effectList")
        self.catalog.setIconSize(QSize(48, 30))
        self.catalog.setDragEnabled(True)
        self.catalog.setFixedHeight(138)
        self.catalog.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalog.setToolTip("Doble clic, o arrastra sobre un clip de la línea de tiempo")
        layout.addWidget(self.catalog)
        sample = _sample_image()
        for definition in registry.all_effects():
            image = process_qimage(sample, stack.active_ops([_demo_instance(definition)]))
            item = QListWidgetItem(QIcon(QPixmap.fromImage(image)), definition.name)
            item.setData(Qt.ItemDataRole.UserRole, definition.id)
            self.catalog.addItem(item)

        self.original_btn = QPushButton("Original (quitar filtro)")
        layout.addWidget(self.original_btn)

        self.target_label = QLabel()
        self.target_label.setObjectName("effectTarget")
        self.target_label.setWordWrap(True)
        layout.addWidget(self.target_label)

        self.applied = QListWidget()
        self.applied.setObjectName("effectList")
        self.applied.setFixedHeight(64)
        layout.addWidget(self.applied)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.up_btn, self.down_btn = QPushButton("↑"), QPushButton("↓")
        self.reset_btn, self.remove_btn = QPushButton("↺"), QPushButton("✕")
        for button, tip in ((self.up_btn, "Aplicar antes"), (self.down_btn, "Aplicar después"),
                            (self.reset_btn, "Restablecer"), (self.remove_btn, "Eliminar")):
            button.setObjectName("effectButton")
            button.setToolTip(tip)
            row.addWidget(button)
        layout.addLayout(row)

        self.properties = QVBoxLayout()
        layout.addLayout(self.properties)
        layout.addStretch()
        self._controls = []                # (instancia, parámetro, slider, spin, caja)

        self.search.textChanged.connect(self._filter)
        self.category.currentTextChanged.connect(self._filter)
        self.catalog.itemDoubleClicked.connect(
            lambda item: self.apply_effect(item.data(Qt.ItemDataRole.UserRole)))
        self.applied.currentItemChanged.connect(self._on_applied_selected)
        self.applied.itemChanged.connect(self._on_applied_checked)
        self.up_btn.clicked.connect(lambda: self._edit("Reordenar efectos", stack.move_effect, -1))
        self.down_btn.clicked.connect(lambda: self._edit("Reordenar efectos", stack.move_effect, 1))
        self.reset_btn.clicked.connect(lambda: self._edit("Restablecer efecto", stack.reset_effect))
        self.remove_btn.clicked.connect(lambda: self._edit("Eliminar efecto", stack.remove_effect))
        self.original_btn.clicked.connect(self.remove_filters)
        self.refresh()

    # ------------------------------------------------------------- modelo

    def target_clip(self):
        try:
            selected = self.window.timeline.scene.selectedItems()
        except RuntimeError:               # la escena ya se destruyó al cerrar
            return None
        return next((i.clip for i in selected if isinstance(i, ClipItem)), None)

    def _changed(self):
        self.window.ui.preview.refresh_effects()
        self.window.timeline.viewport().update()
        for item in self.window.timeline.scene.items():
            if isinstance(item, ClipItem):
                item.update()

    def apply_effect(self, effect_id, clip=None):
        clip = clip or self.target_clip()
        if clip is None:
            self.target_label.setText("Selecciona primero un clip en la línea de tiempo.")
            return
        with self.window.history.transaction("Aplicar efecto"):
            self._selected_effect = stack.add_effect(clip, effect_id)["id"]
        self._changed()
        self.refresh()

    def remove_filters(self):
        clip = self.target_clip()
        if clip is None:
            return
        filters = [e["id"] for e in clip.effects
                   if (d := registry.get_effect(e["type"])) and d.category == registry.FILTER_CATEGORY]
        with self.window.history.transaction("Quitar filtro"):
            for effect_id in filters:
                stack.remove_effect(clip, effect_id)
        self._changed()
        self.refresh()

    def _edit(self, label, operation, *args):
        clip = self.target_clip()
        if clip is None or self._selected_effect is None:
            return
        with self.window.history.transaction(label):
            operation(clip, self._selected_effect, *args)
        self._changed()
        self.refresh()

    # ----------------------------------------------------------- interfaz

    def _filter(self, _text=None):
        text = self.search.text().casefold()
        category = self.category.currentText()
        for row in range(self.catalog.count()):
            item = self.catalog.item(row)
            definition = registry.get_effect(item.data(Qt.ItemDataRole.UserRole))
            item.setHidden(text not in definition.name.casefold()
                           or category not in ("Todas", definition.category))

    def refresh(self, *_):
        if self._sliding:
            return
        clip = self.target_clip()
        effects = clip.effects if clip is not None else []
        ids = [e["id"] for e in effects]
        if self._selected_effect not in ids:
            self._selected_effect = ids[-1] if ids else None
        if clip is None:
            self.target_label.setText("Selecciona un clip en la línea de tiempo.")
        else:
            self.target_label.setText(f"Efectos del clip ({len(effects)}):")

        self.applied.blockSignals(True)
        self.applied.clear()
        for instance in effects:
            definition = registry.get_effect(instance["type"])
            item = QListWidgetItem(definition.name if definition else f"{instance['type']} (no disponible)")
            item.setData(Qt.ItemDataRole.UserRole, instance["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if instance["enabled"] else Qt.CheckState.Unchecked)
            self.applied.addItem(item)
            if instance["id"] == self._selected_effect:
                self.applied.setCurrentItem(item)
        self.applied.blockSignals(False)
        self._build_properties()

    def _on_applied_selected(self, item, _previous=None):
        self._selected_effect = item.data(Qt.ItemDataRole.UserRole) if item else None
        self._build_properties()

    def _on_applied_checked(self, item):
        clip = self.target_clip()
        if clip is None:
            return
        enabled = item.checkState() == Qt.CheckState.Checked
        effect_id = item.data(Qt.ItemDataRole.UserRole)
        instance = stack.find_effect(clip, effect_id)
        if instance is None or instance["enabled"] == enabled:
            return
        self._selected_effect = effect_id
        with self.window.history.transaction("Activar efecto" if enabled else "Desactivar efecto"):
            stack.set_enabled(clip, effect_id, enabled)
        self._changed()

    def _build_properties(self):
        clip = self.target_clip()
        instance = stack.find_effect(clip, self._selected_effect) if clip is not None else None
        definition = registry.get_effect(instance["type"]) if instance else None
        for button in (self.up_btn, self.down_btn, self.remove_btn):
            button.setEnabled(instance is not None)
        self.reset_btn.setEnabled(definition is not None)
        self.original_btn.setEnabled(clip is not None)

        params = definition.params if definition else ()
        keys = [(instance["id"], p.key) for p in params] if instance else []
        if keys != [(c[0], c[1]) for c in self._controls]:
            for *_head, box in self._controls:
                box.hide()
                self.properties.removeWidget(box)
                box.deleteLater()
            self._controls = [self._make_control(instance["id"], p) for p in params]
        values = stack.param_values(instance) if definition else {}
        for _id, key, slider, spin, _box in self._controls:
            for widget, value in ((slider, round(values[key])), (spin, values[key])):
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)

    def _make_control(self, effect_id, param):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 2, 0, 2)
        top = QHBoxLayout()
        top.addWidget(QLabel(param.label))
        spin = QDoubleSpinBox()
        spin.setRange(param.minimum, param.maximum)
        spin.setSingleStep(param.step)
        spin.setDecimals(0)
        spin.setKeyboardTracking(False)
        top.addWidget(spin)
        layout.addLayout(top)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(int(param.minimum), int(param.maximum))
        layout.addWidget(slider)
        self.properties.addWidget(box)

        def commit(value):
            clip = self.target_clip()
            if clip is None:
                return
            with self.window.history.transaction("Ajustar efecto"):
                stack.set_param(clip, effect_id, param.key, float(value))
            for widget, shown in ((slider, round(value)), (spin, float(value))):
                widget.blockSignals(True)
                widget.setValue(shown)
                widget.blockSignals(False)
            self._changed()

        def pressed():                     # un arrastre = un solo Deshacer
            self._sliding = True
            self.window.history.begin_interaction()

        def released():
            self.window.history.end_interaction()
            self._sliding = False
            self.refresh()

        slider.valueChanged.connect(commit)
        slider.sliderPressed.connect(pressed)
        slider.sliderReleased.connect(released)
        spin.valueChanged.connect(commit)
        return effect_id, param.key, slider, spin, box


class _TimelineDrop(QObject):
    """Acepta efectos arrastrados sobre un clip sin tocar la lógica de la timeline."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel

    def eventFilter(self, viewport, event):
        if event.type() not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        if not event.mimeData().hasFormat(EFFECT_MIME):
            return False
        view = self.panel.window.timeline
        item = view.itemAt(event.position().toPoint())
        while item is not None and not isinstance(item, ClipItem):
            item = item.parentItem()
        if event.type() == QEvent.Type.DragEnter or item is not None:
            event.acceptProposedAction()
        else:
            event.ignore()
        if event.type() == QEvent.Type.Drop and item is not None:
            effect_id = bytes(event.mimeData().data(EFFECT_MIME)).decode("utf-8")
            if registry.get_effect(effect_id) is not None:
                view.scene.clearSelection()
                item.setSelected(True)
                self.panel.apply_effect(effect_id, item.clip)
        return True


def install_effects_panel(window):
    panel = EffectsPanel(window)
    window.effects_panel = panel
    window.ui.effects_page = window.ui.stack.addWidget(panel)
    drop = _TimelineDrop(panel)
    window.timeline.viewport().installEventFilter(drop)
    window.timeline.scene.selectionChanged.connect(panel.refresh)
    window.history.stack.indexChanged.connect(panel.refresh)
    return panel

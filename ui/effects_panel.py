"""Efectos al estilo de un editor de escritorio.

- Catálogo (panel izquierdo): miniaturas por categoría para arrastrar al clip
  de la línea de tiempo o a la vista previa (o doble clic).
- Propiedades (panel derecho): transformación del clip y una tarjeta plegable
  por cada efecto aplicado.

Ninguno guarda estado propio de efectos: todo se lee y escribe en el clip,
dentro de una transacción del historial global.
"""

import os

import numpy as np
from PySide6.QtCore import QByteArray, QEvent, QMimeData, QObject, QSize, Qt
from PySide6.QtGui import QDrag, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSlider, QToolButton,
    QVBoxLayout, QWidget,
)

from effects import registry
from effects import stack
from effects.preview import process_qimage
from export.exporter import _probe_size
from timeline.items import ClipItem

EFFECT_MIME = "application/x-nako-effect"
ORIGINAL = "original"            # tarjeta que quita el filtro
GRID = QSize(96, 82)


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


def _selected_clip(window):
    try:
        selected = window.timeline.scene.selectedItems()
    except RuntimeError:               # la escena ya se destruyó al cerrar
        return None
    return next((i.clip for i in selected if isinstance(i, ClipItem)), None)


def _model_changed(window, replan=True):
    window.ui.preview.refresh_effects()
    for item in window.timeline.scene.items():
        if isinstance(item, ClipItem):
            item.update()
    # Las transiciones dependen de si el clip tapa al anterior: replanificar.
    preview_at = getattr(window, "preview_clip_at", None)
    if replan and preview_at and window.timeline.project.transitions:
        timeline = window.timeline
        playback = getattr(window, "playback", None)
        preview_at(timeline.cursor_x / timeline.pps,
                   autoplay=bool(playback and playback.is_playing))


def _scroll_page(owner, name):
    """Página desplazable transparente; devuelve el layout del contenido."""
    outer = QVBoxLayout(owner)
    outer.setContentsMargins(0, 0, 0, 0)
    scroll = QScrollArea()
    scroll.setObjectName(name)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    outer.addWidget(scroll)
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 4, 0)
    layout.setSpacing(6)
    scroll.setWidget(body)
    return layout


class Section(QWidget):
    """Encabezado plegable con cuerpo, como las secciones de un inspector."""

    def __init__(self, title, expanded=True, on_toggle=None):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.header = QHBoxLayout()
        self.header.setSpacing(4)
        self.toggle = QToolButton()
        self.toggle.setObjectName("sectionHeader")
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(expanded)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.addWidget(self.toggle)
        self.header.addStretch()
        layout.addLayout(self.header)
        self.body = QWidget()
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(4, 0, 0, 4)
        self.content.setSpacing(4)
        layout.addWidget(self.body)

        def apply(opened):
            self.toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
            self.body.setVisible(opened)
            if on_toggle:
                on_toggle(opened)

        self.toggle.toggled.connect(apply)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)


class _Grid(QListWidget):
    """Cuadrícula de miniaturas que crece con el panel, sin barra propia."""

    def __init__(self):
        super().__init__()
        self.setObjectName("effectGrid")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setIconSize(QSize(80, 50))
        self.setGridSize(GRID)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def fit_height(self):
        visible = sum(not self.item(i).isHidden() for i in range(self.count()))
        columns = max(1, (self.width() - 4) // GRID.width())
        self.setFixedHeight(-(-visible // columns) * GRID.height() + 6)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_height()

    def startDrag(self, _actions):
        item = self.currentItem()
        effect_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if effect_id in (None, ORIGINAL):
            return
        mime = QMimeData()
        mime.setData(EFFECT_MIME, QByteArray(effect_id.encode("utf-8")))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(self.iconSize()))
        drag.exec(Qt.DropAction.CopyAction)


class EffectsPanel(QWidget):
    """Catálogo de efectos."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = _scroll_page(self, "effectsScroll")
        self.search = QLineEdit()
        self.search.setObjectName("effectSearch")
        self.search.setPlaceholderText("Buscar efectos…")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        hint = QLabel("Arrastra un efecto sobre el clip o la vista previa.")
        hint.setObjectName("effectTarget")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        sample = _sample_image()
        self.sections = []                      # (sección, cuadrícula)
        for category in registry.CATEGORIES:
            section, grid = Section(category), _Grid()
            section.content.addWidget(grid)
            layout.addWidget(section)
            self.sections.append((section, grid))
            entries = [(d.id, d.name, stack.active_ops([_demo_instance(d)]))
                       for d in registry.all_effects() if d.category == category]
            if category == registry.FILTER_CATEGORY:
                entries.insert(0, (ORIGINAL, "Original", []))
            for effect_id, name, ops in entries:
                image = process_qimage(sample, ops) if ops else sample
                icon = QPixmap.fromImage(image).scaled(
                    grid.iconSize(), Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                item = QListWidgetItem(QIcon(icon), name)
                item.setData(Qt.ItemDataRole.UserRole, effect_id)
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                item.setToolTip(name)
                grid.addItem(item)
            grid.itemDoubleClicked.connect(
                lambda item: self.apply_effect(item.data(Qt.ItemDataRole.UserRole)))
        layout.addStretch()
        self.search.textChanged.connect(self._filter)

    def _filter(self, text):
        text = text.casefold()
        for section, grid in self.sections:
            matches = 0
            for row in range(grid.count()):
                item = grid.item(row)
                item.setHidden(text not in item.text().casefold())
                matches += not item.isHidden()
            section.setVisible(matches > 0)
            if text and matches:
                section.toggle.setChecked(True)
            grid.fit_height()

    def apply_effect(self, effect_id, clip=None):
        clip = clip or _selected_clip(self.window)
        properties = self.window.properties_panel
        if clip is None:
            properties.show_hint("Selecciona primero un clip en la línea de tiempo.")
            return
        if effect_id == ORIGINAL:
            filters = [e["id"] for e in clip.effects
                       if (d := registry.get_effect(e["type"])) and d.category == registry.FILTER_CATEGORY]
            with self.window.history.transaction("Quitar filtro"):
                for instance_id in filters:
                    stack.remove_effect(clip, instance_id)
        else:
            with self.window.history.transaction("Aplicar efecto"):
                stack.add_effect(clip, effect_id)
        _model_changed(self.window)
        properties.refresh()


class PropertiesPanel(QWidget):
    """Transformación y efectos del clip seleccionado."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self._sliding = False
        self._media_sizes = {}
        self._collapsed = set()                 # ids de efectos plegados (solo vista)
        self._cards_key = None
        self.cards = {}                         # id de efecto -> controles
        layout = _scroll_page(self, "propertiesScroll")

        self.title = QLabel()
        self.title.setObjectName("effectTarget")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)

        self.transform_section = Section("Transformar")
        self._build_transform(self.transform_section.content)
        layout.addWidget(self.transform_section)

        self.effects_layout = QVBoxLayout()
        self.effects_layout.setSpacing(4)
        layout.addLayout(self.effects_layout)

        self.animation_section = Section("Animación")
        self._build_animation(self.animation_section.content)
        layout.addWidget(self.animation_section)

        layout.addStretch()
        self.refresh()

    def target_clip(self):
        return _selected_clip(self.window)

    def show_hint(self, text):
        self.title.setText(text)

    def _changed(self):
        _model_changed(self.window, replan=not self._sliding)

    # ----------------------------------------------------------- controles

    def _slider_box(self, label, minimum, maximum, write):
        """Deslizador + valor numérico; `write(valor)` modifica el modelo."""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        top = QHBoxLayout()
        top.addWidget(QLabel(label))
        top.addStretch()
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(0)
        spin.setKeyboardTracking(False)
        spin.setFixedWidth(64)
        top.addWidget(spin)
        layout.addLayout(top)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(int(minimum), int(maximum))
        layout.addWidget(slider)

        def commit(value):
            write(float(value))
            self._show_value(slider, spin, value)
            self._changed()

        def pressed():                     # un arrastre = un solo Deshacer
            self._sliding = True
            self.window.history.begin_interaction()

        def released():
            self.window.history.end_interaction()
            self._sliding = False
            self._changed()
            self.refresh()

        slider.valueChanged.connect(commit)
        slider.sliderPressed.connect(pressed)
        slider.sliderReleased.connect(released)
        spin.valueChanged.connect(commit)
        return slider, spin, box

    @staticmethod
    def _show_value(slider, spin, value):
        for widget, shown in ((slider, round(value)), (spin, float(value))):
            widget.blockSignals(True)
            widget.setValue(shown)
            widget.blockSignals(False)

    # ------------------------------------------------------------- efectos

    def _edit(self, label, operation, effect_id, *args):
        clip = self.target_clip()
        if clip is None:
            return
        with self.window.history.transaction(label):
            operation(clip, effect_id, *args)
        self._changed()
        self.refresh()

    def set_param(self, effect_id, key, value):
        clip = self.target_clip()
        if clip is None:
            return
        with self.window.history.transaction("Ajustar efecto"):
            stack.set_param(clip, effect_id, key, value)

    def _make_card(self, instance):
        effect_id = instance["id"]
        definition = registry.get_effect(instance["type"])
        name = definition.name if definition else f"{instance['type']} (no disponible)"

        def remember(opened):
            (self._collapsed.discard if opened else self._collapsed.add)(effect_id)

        card = Section(name, effect_id not in self._collapsed, remember)
        enabled = QCheckBox()
        enabled.setToolTip("Activar o desactivar")
        card.header.addWidget(enabled)
        remove = self._small_button("✕", "Eliminar")
        card.header.addWidget(remove)
        controls = {}
        for p in (definition.params if definition else ()):
            slider, spin, box = self._slider_box(
                p.label, p.minimum, p.maximum,
                lambda value, key=p.key: self.set_param(effect_id, key, value))
            card.content.addWidget(box)
            controls[p.key] = (slider, spin)
        row = QHBoxLayout()
        row.addStretch()
        up, down = self._small_button("↑", "Aplicar antes"), self._small_button("↓", "Aplicar después")
        reset = self._small_button("↺", "Restablecer")
        for button in (up, down, reset):
            row.addWidget(button)
        card.content.addLayout(row)

        enabled.toggled.connect(lambda on: self._edit(
            "Activar efecto" if on else "Desactivar efecto", stack.set_enabled, effect_id, on))
        remove.clicked.connect(lambda: self._edit("Eliminar efecto", stack.remove_effect, effect_id))
        up.clicked.connect(lambda: self._edit("Reordenar efectos", stack.move_effect, effect_id, -1))
        down.clicked.connect(lambda: self._edit("Reordenar efectos", stack.move_effect, effect_id, 1))
        reset.clicked.connect(lambda: self._edit("Restablecer efecto", stack.reset_effect, effect_id))
        return {"widget": card, "enabled": enabled, "controls": controls,
                "remove": remove, "up": up, "down": down, "reset": reset}

    @staticmethod
    def _small_button(text, tip):
        button = QToolButton()
        button.setObjectName("cardButton")
        button.setText(text)
        button.setToolTip(tip)
        return button


    def refresh(self, *_):
        if self._sliding:
            return

        clip = self.target_clip()
        effects = clip.effects if clip is not None else []

        if clip is None:
            self.title.setText(
                "Selecciona un clip en la línea de tiempo para ver sus propiedades."
            )
        else:
            self.title.setText(
                os.path.basename(clip.source.replace("\\", "/"))
            )

        self.transform_section.setVisible(clip is not None)
        self._refresh_transform(clip)

        key = tuple((clip.id, e["id"]) for e in effects) if clip is not None else ()

        if key != self._cards_key:
            for card in self.cards.values():
                card["widget"].hide()
                self.effects_layout.removeWidget(card["widget"])
                card["widget"].deleteLater()

            self.cards = {}

            for instance in effects:
                card = self.cards[instance["id"]] = self._make_card(instance)
                self.effects_layout.addWidget(card["widget"])

            self._cards_key = key

        for instance in effects:
            card = self.cards[instance["id"]]

            card["enabled"].blockSignals(True)
            card["enabled"].setChecked(instance["enabled"])
            card["enabled"].blockSignals(False)

            for name, value in stack.param_values(instance).items():
                self._show_value(*card["controls"][name], value)

        # Actualizar sección de animación
        self.animation_section.setVisible(clip is not None)

        self.animation_effect.blockSignals(True)
        previous = self.animation_effect.currentData()
        self.animation_effect.clear()

        for instance in effects:
            definition = registry.get_effect(instance["type"])
            if definition:
                self.animation_effect.addItem(
                    definition.name, instance["id"]
                )

        index = self.animation_effect.findData(previous)
        if index >= 0:
            self.animation_effect.setCurrentIndex(index)

        self.animation_effect.blockSignals(False)
        self._refresh_animation_params()


    def _build_animation(self, layout):
        self.animation_effect = QComboBox()
        self.animation_param = QComboBox()
        self.animation_enabled = QCheckBox("Activar animación")
        self.animation_type = QComboBox()
        self.animation_type.addItem("Pulso", "pulse")
        self.animation_type.addItem("Oscilación", "oscillation")
        self.animation_type.addItem("Vibración", "vibration")
        self.animation_type.addItem("Keyframes", "keyframes")

        layout.addWidget(QLabel("Efecto"))
        layout.addWidget(self.animation_effect)
        layout.addWidget(QLabel("Propiedad"))
        layout.addWidget(self.animation_param)
        layout.addWidget(self.animation_enabled)
        layout.addWidget(QLabel("Tipo"))
        layout.addWidget(self.animation_type)

        self.animation_speed = QDoubleSpinBox()
        self.animation_speed.setRange(0.0, 20.0)
        self.animation_speed.setSingleStep(0.1)
        self.animation_speed.setValue(1.0)

        self.animation_amplitude = QDoubleSpinBox()
        self.animation_amplitude.setRange(0.0, 2.0)
        self.animation_amplitude.setSingleStep(0.05)
        self.animation_amplitude.setValue(0.5)

        self.animation_phase = QDoubleSpinBox()
        self.animation_phase.setRange(-360.0, 360.0)
        self.animation_phase.setSuffix("°")

        for label, widget in (
            ("Velocidad", self.animation_speed),
            ("Amplitud", self.animation_amplitude),
            ("Fase", self.animation_phase),
        ):
            layout.addWidget(QLabel(label))
            layout.addWidget(widget)

        self.animation_effect.currentIndexChanged.connect(
            self._refresh_animation_params
        )
        self.animation_param.currentIndexChanged.connect(
            self._refresh_animation_controls
        )

        self.animation_enabled.toggled.connect(self._save_animation)
        self.animation_type.currentIndexChanged.connect(self._save_animation)
        self.animation_speed.valueChanged.connect(self._save_animation)
        self.animation_amplitude.valueChanged.connect(self._save_animation)
        self.animation_phase.valueChanged.connect(self._save_animation)

    def _animation_selection(self):
        clip = self.target_clip()
        if clip is None:
            return None, None, None

        effect_id = self.animation_effect.currentData()
        key = self.animation_param.currentData()

        instance = stack.find_effect(clip, effect_id) if effect_id else None
        if instance is None or key is None:
            return clip, None, None

        return clip, instance, key

    def _refresh_animation_params(self, *_):
        clip = self.target_clip()
        effect_id = self.animation_effect.currentData()
        instance = stack.find_effect(clip, effect_id) if clip and effect_id else None

        self.animation_param.blockSignals(True)
        self.animation_param.clear()

        if instance:
            definition = registry.get_effect(instance["type"])
            if definition:
                for param in definition.params:
                    self.animation_param.addItem(param.label, param.key)

        self.animation_param.blockSignals(False)
        self._refresh_animation_controls()

    def _refresh_animation_controls(self, *_):
        clip, instance, key = self._animation_selection()
        enabled = instance is not None

        for widget in (
            self.animation_param,
            self.animation_enabled,
            self.animation_type,
            self.animation_speed,
            self.animation_amplitude,
            self.animation_phase,
        ):
            widget.setEnabled(enabled)

        if not enabled:
            return

        animation = (instance.get("animations") or {}).get(key, {})
        if not isinstance(animation, dict):
            animation = {}

        widgets = (
            (self.animation_enabled, animation.get("enabled", False)),
            (self.animation_type, animation.get("type", "pulse")),
            (self.animation_speed, animation.get("speed", 1.0)),
            (self.animation_amplitude, animation.get("amplitude", 0.5)),
            (self.animation_phase, animation.get("phase", 0.0)),
        )

        for widget, value in widgets:
            widget.blockSignals(True)
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QComboBox):
                index = widget.findData(value)
                widget.setCurrentIndex(max(0, index))
            else:
                widget.setValue(float(value))
            widget.blockSignals(False)

        keyframes = self.animation_type.currentData() == "keyframes"
        self.animation_speed.setEnabled(not keyframes)
        self.animation_amplitude.setEnabled(not keyframes)
        self.animation_phase.setEnabled(not keyframes)

    def _save_animation(self, *_):
        clip, instance, key = self._animation_selection()
        if instance is None:
            return

        animation = {
            "enabled": self.animation_enabled.isChecked(),
            "type": self.animation_type.currentData(),
            "speed": self.animation_speed.value(),
            "amplitude": self.animation_amplitude.value(),
            "phase": self.animation_phase.value(),
        }

        with self.window.history.transaction("Configurar animación"):
            stack.set_animation(clip, instance["id"], key, animation)

        self._changed()



    # ------------------------------------------------------ transformaciones
    # Editan los campos del propio clip: los mismos que mueven los controles
    # de la preview y que usa la exportación.

    def _build_transform(self, layout):
        width, height = self.window.project.resolution
        self._transform = {}
        for key, label, low, high in (
            ("scale", "Escala (%)", 10, 400),
            ("x", "Posición X", -int(width), int(width)),
            ("y", "Posición Y", -int(height), int(height)),
            ("rotation", "Rotación (°)", -180, 180),
            ("opacity", "Opacidad (%)", 0, 100),
        ):
            slider, spin, box = self._slider_box(
                label, low, high, lambda value, k=key: self.set_transform(k, value))
            layout.addWidget(box)
            self._transform[key] = (slider, spin, box)
        self.transform_reset = QPushButton("Restablecer")
        self.transform_reset.clicked.connect(self.reset_transform)
        layout.addWidget(self.transform_reset)

    def _fit_size(self, clip):
        """Tamaño del clip al 100 % (ajustado al lienzo), o None si no se conoce."""
        size = self.window.ui.preview._layer_natural_sizes.get(clip.id)
        if not size:
            if clip.source not in self._media_sizes:
                self._media_sizes[clip.source] = _probe_size(clip.source)
            size = self._media_sizes[clip.source]
        if min(size) <= 0:
            return None
        width, height = self.window.project.resolution
        k = min(width / size[0], height / size[1])
        return size[0] * k, size[1] * k

    def set_transform(self, key, value):
        clip = self.target_clip()
        if clip is None:
            return
        with self.window.history.transaction("Transformar"):
            if key == "scale":
                fit = self._fit_size(clip)
                if fit is None:
                    return
                width, height = (clip.width, clip.height) if clip.width and clip.height else fit
                factor = (value / 100.0) / (width / fit[0])   # conserva la proporción actual
                width, height = width * factor, height * factor
                natural = abs(width - fit[0]) < 0.5 and abs(height - fit[1]) < 0.5
                clip.width, clip.height = (None, None) if natural else (width, height)
            elif key == "opacity":
                clip.opacity = value / 100.0
            else:
                setattr(clip, key, float(value))

    def reset_transform(self):
        clip = self.target_clip()
        if clip is None:
            return
        with self.window.history.transaction("Restablecer transformación"):
            clip.x = clip.y = clip.rotation = 0.0
            clip.opacity = 1.0
            clip.width = clip.height = None
        self._changed()
        self.refresh()

    def _refresh_transform(self, clip):
        self.transform_reset.setEnabled(clip is not None)
        for _slider, _spin, box in self._transform.values():
            box.setEnabled(clip is not None)
        if clip is None:
            return
        width, height = self.window.project.resolution
        for key, limit in (("x", width), ("y", height)):
            slider, spin, _box = self._transform[key]
            for widget in (slider, spin):
                widget.blockSignals(True)
                widget.setRange(-int(limit), int(limit))
                widget.blockSignals(False)
        fit = self._fit_size(clip) if clip.width and clip.height else None
        values = {
            "scale": 100.0 * clip.width / fit[0] if fit else 100.0,
            "x": clip.x,
            "y": clip.y,
            "rotation": (clip.rotation + 180.0) % 360.0 - 180.0,
            "opacity": 100.0 * (1.0 if clip.opacity is None else clip.opacity),
        }
        for key, value in values.items():
            self._show_value(*self._transform[key][:2], value)


class _EffectDrop(QObject):
    """Acepta efectos arrastrados sobre la línea de tiempo o la vista previa."""

    def __init__(self, window):
        super().__init__(window.effects_panel)
        self.window = window

    def _target(self, watched, position):
        """(clip, ítem de la timeline) bajo el cursor."""
        view = self.window.timeline
        if watched is view.viewport():
            item = view.itemAt(position.toPoint())
            while item is not None and not isinstance(item, ClipItem):
                item = item.parentItem()
            return (item.clip, item) if item is not None else (None, None)
        clip = self.window.ui.preview._find_layer_at(position)
        return clip, view._items_by_clip_id.get(clip.id) if clip is not None else None

    def eventFilter(self, watched, event):
        if event.type() not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        if not event.mimeData().hasFormat(EFFECT_MIME):
            return False
        clip, item = self._target(watched, event.position())
        if event.type() == QEvent.Type.DragEnter or item is not None:
            event.acceptProposedAction()
        else:
            event.ignore()
        if event.type() == QEvent.Type.Drop and item is not None:
            effect_id = bytes(event.mimeData().data(EFFECT_MIME)).decode("utf-8")
            if registry.get_effect(effect_id) is not None:
                self.window.timeline.scene.clearSelection()
                item.setSelected(True)
                self.window.effects_panel.apply_effect(effect_id, clip)
        return True


def install_effects_panel(window):
    window.properties_panel = properties = PropertiesPanel(window)
    host = getattr(window.ui, "properties_host", None)
    if host is not None:
        host.addWidget(properties)
    window.effects_panel = catalog = EffectsPanel(window)
    window.ui.effects_page = window.ui.stack.addWidget(catalog)

    drop = _EffectDrop(window)
    window.timeline.viewport().installEventFilter(drop)
    window.ui.preview.setAcceptDrops(True)
    window.ui.preview.installEventFilter(drop)
    window.timeline.scene.selectionChanged.connect(properties.refresh)
    window.history.stack.indexChanged.connect(properties.refresh)
    return catalog

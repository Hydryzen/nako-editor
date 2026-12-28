"""Herramienta de texto: botón en la sección Texto y edición sobre el preview."""
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QColorDialog, QFontComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from project.models import TextClip
from ui.text_render import DEFAULT_FONT, canvas_position, render_text_image

TEXT_PAGE = 4          # índice de "text" en EditorUI.select_rail
HANDLE = 10.0
MIN_BOX = 40.0
SIGNS = {"tl": (-1, -1), "tc": (0, -1), "tr": (1, -1), "ml": (-1, 0),
         "mr": (1, 0), "bl": (-1, 1), "bc": (0, 1), "br": (1, 1)}
CURSORS = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
           "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
           "tc": Qt.CursorShape.SizeVerCursor, "bc": Qt.CursorShape.SizeVerCursor,
           "ml": Qt.CursorShape.SizeHorCursor, "mr": Qt.CursorShape.SizeHorCursor}


class _Toolbar(QFrame):
    def mousePressEvent(self, event):
        event.accept()


class _InlineEditor(QPlainTextEdit):
    def __init__(self, overlay):
        super().__init__(overlay)
        self.overlay = overlay
        option = self.document().defaultTextOption()
        option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.document().setDefaultTextOption(option)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.overlay.finish_edit(commit=False)
        elif (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
              and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.overlay.finish_edit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self.overlay.finish_edit()


class TextOverlayWidget(QWidget):
    def __init__(self, window):
        super().__init__(window.ui.preview)
        self.window_ = window
        self.preview = window.ui.preview
        self.selected_id = None
        self.editing_id = None
        self._project = window.project
        self._drag = None          # (modo, punto inicial, rect inicial en lienzo)
        self._signature = None
        self._cache = {}
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._build_toolbar()
        self.editor = _InlineEditor(self)
        self.editor.hide()
        self.preview.installEventFilter(self)
        self.setGeometry(self.preview.rect())
        self.show()
        # Sondeo ligero: cubre reproducción, seek, undo/redo y carga de proyecto.
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(33)

    def _build_toolbar(self):
        self.toolbar = _Toolbar(self)
        self.toolbar.setStyleSheet(
            "QFrame { background:#19162b; border:1px solid #8b5cf6; border-radius:6px; }"
            "QPushButton, QSpinBox, QComboBox { background:#221e38; color:#e6e2f5;"
            " border:1px solid #343052; border-radius:4px; padding:3px 6px; }"
        )
        row = QHBoxLayout(self.toolbar)
        row.setContentsMargins(5, 4, 5, 4)
        self.color_btn = QPushButton("Color")
        self.color_btn.clicked.connect(self.pick_color)
        self.size_box = QSpinBox()
        self.size_box.setRange(8, 500)
        self.size_box.setKeyboardTracking(False)
        self.size_box.valueChanged.connect(lambda v: self.set_property("font_size", float(v), "Tamaño de texto"))
        self.font_box = QFontComboBox()
        self.font_box.setFontFilters(QFontComboBox.FontFilter.ScalableFonts)
        self.font_box.setMaximumWidth(150)
        self.font_box.currentFontChanged.connect(
            lambda f: self.set_property("font_family", f.family(), "Fuente de texto"))
        self.delete_btn = QPushButton("Eliminar")
        self.delete_btn.clicked.connect(self.delete_selected)
        for widget in (self.color_btn, self.size_box, self.font_box, self.delete_btn):
            row.addWidget(widget)
        self.toolbar.hide()

    # -------------------------------------------------------- modelo
    @property
    def history(self):
        return self.window_.timeline.history

    def playhead(self) -> float:
        timeline = self.window_.timeline
        return timeline.cursor_x / timeline.pps if timeline.pps > 0 else 0.0

    def visible_clips(self):
        t = self.playhead()
        return sorted((c for c in self.window_.project.text_clips if c.is_visible_at(t)),
                      key=lambda c: (c.track, c.timeline_start))

    def selected(self):
        return next((c for c in self.visible_clips() if c.id == self.selected_id), None)

    def add_text(self):
        self.finish_edit()
        project = self.window_.project
        canvas_w, canvas_h = project.resolution
        clip = TextClip.new(self.playhead(), width=canvas_w * 0.5, height=canvas_h * 0.2,
                            font_size=max(8.0, round(canvas_h / 15)))
        end = clip.timeline_start + clip.duration
        used = {c.track for c in project.text_clips
                if c.timeline_start < end and clip.timeline_start < c.timeline_start + c.duration}
        clip.track = next(i for i in range(len(used) + 1) if i not in used)
        with self.history.transaction("Agregar texto"):
            project.text_clips.append(clip)
            self._refresh_timeline()
        self.select(clip.id)
        return clip

    def set_property(self, name, value, label):
        clip = self.selected()
        if clip is None or getattr(clip, name) == value:
            return
        with self.history.transaction(label):
            setattr(clip, name, value)
        self.sync()

    def delete_selected(self):
        self.finish_edit(commit=False)
        clip = self.selected()
        if clip is None:
            return
        with self.history.transaction("Eliminar texto"):
            self.window_.project.text_clips.remove(clip)
            self._refresh_timeline()
        self.select(None)

    def pick_color(self):
        clip = self.selected()
        if clip is None:
            return
        original = clip.color
        dialog = QColorDialog(QColor(original), self.window_ if isinstance(self.window_, QWidget) else None)
        dialog.currentColorChanged.connect(lambda c: (setattr(clip, "color", c.name().upper()), self.sync()))
        accepted = dialog.exec()
        chosen = dialog.currentColor().name().upper()
        clip.color = original
        if accepted:
            self.set_property("color", chosen, "Color de texto")
        self.sync()

    def _refresh_timeline(self):
        timeline = self.window_.timeline
        if hasattr(timeline, "refresh"):
            timeline.refresh()
            timeline._preview_at_cursor()

    def follow_timeline(self, clip_id, selected):
        """La selección cambió en la timeline."""
        if selected:
            self.selected_id = clip_id
            if getattr(self.preview, "_selected", False):
                self.preview._selected = False
                self.preview.update()
        elif self.selected_id == clip_id:
            self.selected_id = None
        self.sync()

    def select(self, clip_id):
        items = getattr(self.window_.timeline, "_items_by_text_id", {})
        if items:
            if clip_id is not None:
                self.window_.timeline.scene.clearSelection()
            for item_id, item in items.items():
                item.setSelected(item_id == clip_id)
        self.selected_id = clip_id
        if clip_id is not None and getattr(self.preview, "_selected", False):
            self.preview._selected = False
            self.preview.update()
        self.sync()

    # -------------------------------------------------------- geometría
    def frame_rect(self) -> QRectF:
        rect = self.preview._get_pixmap_rect()
        if rect is not None:
            return rect
        canvas_w, canvas_h = self.window_.project.resolution
        area = QRectF(self.preview.contentsRect())
        scale = min(area.width() / canvas_w, area.height() / canvas_h)
        w, h = canvas_w * scale, canvas_h * scale
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def scale(self) -> float:
        return max(1e-6, self.frame_rect().width() / float(self.window_.project.resolution[0]))

    def box(self, clip) -> QRectF:
        frame, s = self.frame_rect(), self.scale()
        x, y = canvas_position(clip, *self.window_.project.resolution)
        return QRectF(frame.x() + x * s, frame.y() + y * s,
                      max(1, round(clip.width)) * s, max(1, round(clip.height)) * s)

    @staticmethod
    def handles(rect):
        c = rect.center()
        return {k: QPointF(c.x() + sx * rect.width() / 2, c.y() + sy * rect.height() / 2)
                for k, (sx, sy) in SIGNS.items()}

    def hit(self, pos):
        """(clip, modo) bajo el puntero; modo es 'move' o el nombre de un manejador."""
        clip = self.selected()
        if clip is not None:
            for name, point in self.handles(self.box(clip)).items():
                if abs(pos.x() - point.x()) <= HANDLE and abs(pos.y() - point.y()) <= HANDLE:
                    return clip, name
        for clip in reversed(self.visible_clips()):
            if self.box(clip).contains(pos):
                return clip, "move"
        return None, None

    # -------------------------------------------------------- refresco
    def sync(self):
        if self.window_.project is not self._project:      # se cargó otro proyecto
            self._project = self.window_.project
            self.selected_id = self.editing_id = self._drag = None
            self._cache.clear()
            self.editor.hide()
        for item in getattr(self.window_.timeline, "_items_by_text_id", {}).values():
            item.update_geometry()      # el zoom puede cambiar sin refresh()
        if self.editing_id and not any(c.id == self.editing_id for c in self.visible_clips()):
            self.finish_edit()
        clips = self.visible_clips()
        clip = self.selected()
        signature = (tuple(tuple(vars(c).values()) for c in clips), self.selected_id,
                     self.editing_id, self.frame_rect().getRect())
        if signature == self._signature:
            return
        self._signature = signature
        self.toolbar.setVisible(clip is not None and self.editing_id is None)
        if clip is not None:
            self.size_box.blockSignals(True)
            self.size_box.setValue(round(clip.font_size))
            self.size_box.blockSignals(False)
            self.font_box.blockSignals(True)
            self.font_box.setCurrentFont(QFont(clip.font_family or DEFAULT_FONT))
            self.font_box.blockSignals(False)
            self.color_btn.setStyleSheet(f"border:2px solid {clip.color};")
            self.toolbar.adjustSize()
            rect = self.box(clip)
            x = min(max(4.0, rect.center().x() - self.toolbar.width() / 2), self.width() - self.toolbar.width() - 4)
            y = rect.top() - self.toolbar.height() - 12
            if y < 4:
                y = min(rect.bottom() + 12, self.height() - self.toolbar.height() - 4)
            self.toolbar.move(round(x), round(y))
        self.raise_()
        self.update()

    def _image(self, clip):
        key = (clip.text, clip.width, clip.height, clip.font_size, clip.color, clip.font_family)
        cached = self._cache.get(clip.id)
        if cached is None or cached[0] != key:
            cached = self._cache[clip.id] = (key, render_text_image(clip))
        return cached[1]

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        painter.setClipRect(self.frame_rect())
        for clip in self.visible_clips():
            if clip.id != self.editing_id:
                painter.drawImage(self.box(clip), self._image(clip))
        painter.restore()
        clip = self.selected()
        if clip is not None:
            rect = self.box(clip)
            painter.setPen(QPen(QColor("#8b5cf6"), 1.5))
            painter.drawRect(rect)
            painter.setBrush(QColor("#ffffff"))
            for point in self.handles(rect).values():
                painter.drawRect(QRectF(point.x() - 4.5, point.y() - 4.5, 9, 9))

    def eventFilter(self, obj, event):
        if obj is self.preview and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.preview.rect())
            self.sync()
        return False

    # -------------------------------------------------------- ratón y teclado
    # event.ignore() deja que el PreviewWidget atienda lo que no sea texto.
    def mousePressEvent(self, event):
        self.finish_edit()
        clip, mode = self.hit(event.position())
        if clip is None or event.button() != Qt.MouseButton.LeftButton:
            if clip is None:
                self.select(None)
            event.ignore()
            return
        self.select(clip.id)
        self.setFocus()
        x, y = canvas_position(clip, *self.window_.project.resolution)
        self.history.begin_interaction()
        self._drag = (mode, event.position(), QRectF(x, y, round(clip.width), round(clip.height)))

    def mouseMoveEvent(self, event):
        clip = self.selected()
        if self._drag is None or clip is None:
            _clip, mode = self.hit(event.position())
            if mode is None:
                self.unsetCursor()
                event.ignore()
            else:
                self.setCursor(CURSORS.get(mode, Qt.CursorShape.SizeAllCursor))
            return
        mode, origin, start = self._drag
        delta = (event.position() - origin) / self.scale()
        rect = QRectF(start)
        if mode == "move":
            rect.translate(delta)
        else:
            sx, sy = SIGNS[mode]
            if sx < 0:
                rect.setLeft(min(start.left() + delta.x(), start.right() - MIN_BOX))
            elif sx > 0:
                rect.setRight(max(start.right() + delta.x(), start.left() + MIN_BOX))
            if sy < 0:
                rect.setTop(min(start.top() + delta.y(), start.bottom() - MIN_BOX))
            elif sy > 0:
                rect.setBottom(max(start.bottom() + delta.y(), start.top() + MIN_BOX))
        canvas_w, canvas_h = self.window_.project.resolution
        clip.width, clip.height = float(round(rect.width())), float(round(rect.height()))
        clip.x = float(round(rect.x()) - (canvas_w - round(clip.width)) // 2)
        clip.y = float(round(rect.y()) - (canvas_h - round(clip.height)) // 2)
        self.sync()

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            event.ignore()
            return
        self._drag = None
        self.history.end_interaction()      # un solo comando por arrastre

    def mouseDoubleClickEvent(self, event):
        clip, _mode = self.hit(event.position())
        if clip is None:
            event.ignore()
            return
        self.select(clip.id)
        self.start_edit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selected():
            self.delete_selected()
        else:
            event.ignore()

    def contextMenuEvent(self, event):
        event.ignore()

    # -------------------------------------------------------- edición in situ
    def start_edit(self):
        clip = self.selected()
        if clip is None:
            return
        self.editing_id = clip.id
        font = QFont(clip.font_family or DEFAULT_FONT)
        font.setPixelSize(max(8, round(clip.font_size * self.scale())))
        self.editor.setStyleSheet(
            f"QPlainTextEdit {{ background:rgba(18,16,32,200); color:{clip.color};"
            f" border:1px dashed #8b5cf6; font-family:'{font.family()}'; font-size:{font.pixelSize()}px; }}")
        self.editor.setPlainText(clip.text)
        self.editor.setGeometry(self.box(clip).toRect())
        self.editor.show()
        self.editor.selectAll()
        self.editor.setFocus()
        self.sync()

    def finish_edit(self, commit=True):
        if self.editing_id is None:
            return
        clip_id, self.editing_id = self.editing_id, None
        text = self.editor.toPlainText()
        self.editor.hide()
        clip = next((c for c in self.window_.project.text_clips if c.id == clip_id), None)
        if commit and clip is not None and clip.text != text:
            with self.history.transaction("Editar texto"):
                clip.text = text
            self._refresh_timeline()
        self.sync()


def install_text_tool(window):
    """Añade el botón a la sección Texto y monta la capa sobre el preview."""
    overlay = TextOverlayWidget(window)
    window.text_overlay = overlay
    window.timeline.text_overlay = overlay

    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(8, 8, 8, 8)
    button = QPushButton("+ Agregar texto")
    button.setObjectName("purple")
    button.clicked.connect(lambda _checked=False: overlay.add_text())
    hint = QLabel("Se crea en la posición del cabezal.\nDoble clic en el preview para editarlo.\n"
                  "Ctrl+Enter confirma, Esc cancela.")
    hint.setWordWrap(True)
    layout.addWidget(button)
    layout.addWidget(hint)
    window.add_text_button = button

    stack = window.ui.stack
    page = stack.widget(TEXT_PAGE)
    if page is not None and page.layout() is not None:
        page.layout().insertWidget(0, panel)
    else:
        while stack.count() < TEXT_PAGE:
            stack.addWidget(QWidget())
        stack.insertWidget(TEXT_PAGE, panel)
    return overlay

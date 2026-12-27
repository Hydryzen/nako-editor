import os
from PySide6.QtCore import Qt, QRectF, QPointF, QMimeData
from PySide6.QtGui import QDrag
from PySide6.QtGui import (
    QPen, QColor, QPainter, QFont, QPainterPath, QPolygonF, QAction
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QStackedWidget, QToolButton, QCheckBox,
    QScrollArea, QGridLayout, QComboBox, QDoubleSpinBox,
    QSlider, QSizePolicy, QMenu
)
from media.media import get_thumb, PreviewWidget
from timeline.timecode import fmt_time

RESOLUTION_PRESETS = [
    ('360p', (640, 360)),
    ('480p', (854, 480)),
    ('720p', (1280, 720)),
    ('1080p', (1920, 1080)),
    ('1440p', (2560, 1440)),
    ('2160p (4K)', (3840, 2160)),
]

# --- Helpers de Dibujo ---

def draw_icon(painter: QPainter, kind: str, cx: float, cy: float, col: QColor):
    painter.save()
    pen = QPen(col, 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.translate(cx, cy)
    
    path = QPainterPath()
    if kind == "media":
        path.moveTo(-11, -6); path.lineTo(-4, -6); path.lineTo(-1, -3)
        path.lineTo(11, -3); path.lineTo(11, 8); path.lineTo(-11, 8)
        path.closeSubpath()
    elif kind == "library":
        path.addRoundedRect(QRectF(-11, -7, 9, 14), 1.5, 1.5)
        path.addRoundedRect(QRectF(2, -7, 9, 14), 1.5, 1.5)
        path.moveTo(-9, 3); path.lineTo(-4, 3)
        path.moveTo(4, 3); path.lineTo(9, 3)
    elif kind == "templates":
        for x, y in [(-11, -7), (1, -7), (-11, 1), (1, 1)]:
            path.addRoundedRect(QRectF(x, y, 10, 7), 1.5, 1.5)
    elif kind == "text":
        path.moveTo(-10, -5); path.lineTo(10, -5)
        path.moveTo(0, -5); path.lineTo(0, 8)
    elif kind == "transitions":
        path.moveTo(-11, -6); path.lineTo(-11, 7); path.lineTo(-1, 0.5); path.closeSubpath()
        path.moveTo(11, -6); path.lineTo(11, 7); path.lineTo(1, 0.5); path.closeSubpath()

    painter.drawPath(path)
    painter.restore()


# --- Componentes Personalizados ---

class RailButton(QToolButton):
    def __init__(self, icon_kind: str, label: str):
        super().__init__()
        self.icon_kind = icon_kind
        self.setText(label)
        self.setCheckable(True)
        self.setFixedSize(76, 74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("""
            QToolButton { background: transparent; border: 1px solid transparent; color: #b9b4d0; font-size: 11px; }
            QToolButton:hover { background: #1d1935; border: 1px solid #2c264a; border-radius: 8px; }
            QToolButton:checked { background: #221d3e; border: 1px solid #4c3b8f; border-radius: 8px; color: #ffffff; }
        """)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = self.width() / 2
        col = QColor("#ffffff") if self.isChecked() else QColor("#b9b4d0")
        draw_icon(painter, self.icon_kind, cx, 24, col)
        painter.setPen(QPen(col))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(QRectF(2, 40, self.width() - 4, 32), 
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, 
                         self.text())

class PlayButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._playing = False
        self.setStyleSheet("background: transparent; border: none;")

    def set_playing(self, playing: bool):
        if self._playing != playing:
            self._playing = playing
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(0, 0, 34, 34))
        p.setBrush(QColor("#121020"))
        if self._playing:
            p.drawRoundedRect(QRectF(11, 11, 12, 12), 2, 2)
        else:
            p.drawPolygon(QPolygonF([QPointF(13, 10), QPointF(13, 24), QPointF(24, 17)]))

class MediaCard(QFrame):
    def __init__(self, path: str, duration: float, on_add, on_select):
        super().__init__()
        self.path = path
        self.on_add = on_add
        self.on_select = on_select
        self.selected = False
        self.setFixedSize(106, 118)
        
        # Estilos específicos de tarjeta
        self._update_style(False)

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(3)

        self.thumb_label = QLabel()
        self.thumb_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   
        self.thumb_label.setFixedSize(98, 56)
        self.thumb_label.setStyleSheet("border-radius: 4px; background: #0b0914; border: none;")
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        pix = get_thumb(path, 0.5, 98, 56)
        if not pix.isNull():
            self.thumb_label.setPixmap(pix.scaled(98, 56, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))

        name = os.path.basename(path)
        short = name if len(name) <= 13 else name[:11] + "..."

        self.name_label = QLabel(short)
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.name_label.setStyleSheet("color: #c8c4dc; font-size: 10px; border: none;")

        self.dur_label = QLabel(fmt_time(duration))
        self.dur_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.dur_label.setStyleSheet("color: #9b6bff; font-size: 10px; font-weight: 600; border: none;")

        v.addWidget(self.thumb_label)
        v.addWidget(self.name_label)
        v.addWidget(self.dur_label)

    def _update_style(self, selected):
        if selected:
            self.setStyleSheet("MediaCard { background: #38275c; border: 2px solid #a855f7; border-radius: 6px; }")
        else:
            self.setStyleSheet("""
                MediaCard { background: #201c36; border: 1px solid #2f2950; border-radius: 6px; }
                MediaCard:hover { background: #2d2549; border: 1px solid #7251a8; }
            """)

    def set_selected(self, selected):
        self.selected = selected
        self._update_style(selected)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_select(self)
            self._drag_start = event.position().toPoint()
            self.setFocus()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton) or not hasattr(self, "_drag_start"):
            return
        distance = (event.position().toPoint() - self._drag_start).manhattanLength()
        if distance < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setText(self.path)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)

class MediaGridContainer(QWidget):
    def __init__(self, on_empty_click):
        super().__init__()
        self.on_empty_click = on_empty_click
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_empty_click()
        super().mousePressEvent(event)


# --- Clase Principal UI ---

class EditorUI:
    def __init__(self, window):
        self.window = window
        self.selected_media = None
        self.build()

    def _load_stylesheet(self):
        current_dir = os.path.dirname(os.path.abspath(__file__))
        style_path = os.path.join(current_dir, 'styles.qss')
        if os.path.exists(style_path):
            try:
                with open(style_path, 'r', encoding='utf-8') as f:
                    return f.read()
            except Exception as e:
                print(f"Error al leer estilos: {e}")
        return ""

    def _btn(self, text, obj_name=None, click=None, tip=None, fixed_size=None):
        """Helper para crear botones limpios"""
        btn = QPushButton(text)
        if obj_name: btn.setObjectName(obj_name)
        if click: btn.clicked.connect(click)
        if tip: btn.setToolTip(tip)
        
        # Corrección: Verificar que ninguno de los valores sea None antes de aplicar
        if fixed_size and all(v is not None for v in fixed_size):
            btn.setFixedSize(*fixed_size)
            
        return btn
    def select_media(self, card):
        if self.selected_media: self.selected_media.set_selected(False)
        self.selected_media = card
        card.set_selected(True)

    def deselect_media(self):
        if self.selected_media:
            self.selected_media.set_selected(False)
            self.selected_media = None

    def build(self):
        window = self.window
        window.setWindowTitle('Nako Editor')
        window.resize(1450, 900)
        window.setStyleSheet(self._load_stylesheet())

        central = QWidget()
        window.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_top_bar())
        
        body = QWidget()
        body_layout = QHBoxLayout(body)
        self.body_layout = body_layout
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root.addWidget(body, 1)

        body_layout.addWidget(self._build_rail())
        body_layout.addWidget(self._build_drawer())
        
        center_wrap = self._build_center_area()
        self.center_wrap = center_wrap
        body_layout.addWidget(center_wrap, 1)

        if "media" in self.rail_buttons:
            self.rail_buttons["media"].setChecked(True)
            self.select_rail("media")

    def _build_top_bar(self):
        top_bar = QFrame()
        top_bar.setObjectName('topBar')
        top_bar.setFixedHeight(48)
        layout = QHBoxLayout(top_bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(10)

        lbl = QLabel('Nako Editor')
        lbl.setStyleSheet('font-size: 14px; font-weight: 700; color: #ffffff;')
        layout.addWidget(lbl)

        proj_btn = QPushButton('Video Project 4  ▾')
        proj_btn.setStyleSheet('background: #1e1a33; border: 1px solid #2e2950; padding: 4px 10px; border-radius: 5px;')
        layout.addWidget(proj_btn)

        layout.addStretch()
        layout.addWidget(self._btn('Guardar', click=self.window.save_project))
        layout.addWidget(self._btn('Abrir', click=self.window.load_project))
        return top_bar

    def _build_rail(self):
        rail = QFrame()
        rail.setObjectName('rail')
        rail.setFixedWidth(78)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(2, 8, 2, 8)
        layout.setSpacing(4)

        self.rail_buttons = {}
        for key, label, kind in [
            ('media', 'Mi multimedia', 'media'), ('library', 'Biblioteca', 'library'),
            ('templates', 'Plantillas', 'templates'), ('text', 'Texto', 'text'),
            ('transitions', 'Transiciones', 'transitions')
        ]:
            rb = RailButton(kind, label)
            rb.clicked.connect(lambda checked, k=key: self.select_rail(k))
            layout.addWidget(rb)
            self.rail_buttons[key] = rb
        
        layout.addStretch()
        return rail

    def _build_drawer(self):
        drawer = QFrame()
        drawer.setObjectName('drawer')
        drawer.setFixedWidth(250)
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.drawer_title = QLabel('Mi multimedia')
        self.drawer_title.setStyleSheet('font-size: 14px; font-weight: 600; color: white;')
        header.addWidget(self.drawer_title)
        header.addStretch()
        layout.addLayout(header)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_media_panel())
        self.stack.addWidget(self._build_transitions_panel())
        
        for _ in range(3):
            w = QWidget()
            l = QVBoxLayout(w)
            lbl = QLabel('Sección en desarrollo')
            lbl.setStyleSheet('color: #8f89ad;')
            l.addWidget(lbl); l.addStretch()
            self.stack.addWidget(w)

        return drawer

    def _build_center_area(self):
        wrap = QWidget()
        layout = QVBoxLayout(wrap)
        self.center_layout = layout
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        
        layout.addWidget(self._build_stage(), 1)
        layout.addWidget(self._build_timeline_container())
        return wrap

    def _build_media_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        btn_imp = self._btn('Importar medios', 'purple', self.window.add_clip)
        btn_imp.setMinimumHeight(34)
        btn_arr = self._btn('▾', 'purple', self.window.add_clip_manual, fixed_size=(28, 34))
        row.addWidget(btn_imp, 1); row.addWidget(btn_arr)
        layout.addLayout(row)

        tools = QHBoxLayout()
        tools.addWidget(QCheckBox()); tools.addStretch()
        layout.addLayout(tools)

        self.media_scroll = QScrollArea()
        self.media_scroll.setWidgetResizable(True)
        container = MediaGridContainer(self.deselect_media)
        self.media_grid = QGridLayout(container)
        self.media_grid.setContentsMargins(0, 0, 0, 0)
        self.media_grid.setSpacing(8)
        self.media_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.media_scroll.setWidget(container)
        layout.addWidget(self.media_scroll, 1)
        return panel

    def _build_transitions_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        
        layout.addWidget(QLabel('Tipo de transición:'))
        from ui.transitions_panel import TransitionsPanel
        self.transitions_panel = TransitionsPanel(self.window)
        layout.addWidget(self.transitions_panel)
        self.trans_combo = QComboBox(); self.trans_combo.addItems(['cross_dissolve', 'crossfade']); self.trans_combo.setVisible(False)
        
        layout.addWidget(QLabel('Duración (s):'))
        self.trans_dur = self.transitions_panel.duration_spin
        
        btn = self._btn('Aplicar al clip seleccionado', 'purple', self.window.apply_transition)
        layout.addWidget(btn); layout.addStretch()
        return panel

    def _show_resolution_menu(self):
        menu = QMenu(self.size_btn)
        current_res = tuple(self.window.project.resolution)
        for label, res in RESOLUTION_PRESETS:
            action = QAction(f'{label}  ({res[0]} × {res[1]})', menu)
            action.setCheckable(True)
            action.setChecked(current_res == res)
            action.triggered.connect(
                lambda checked=False, w=res[0], h=res[1]: self.window.set_project_resolution(w, h)
            )
            menu.addAction(action)
        menu.exec(self.size_btn.mapToGlobal(self.size_btn.rect().bottomLeft()))

    def _build_stage(self):
        stage = QFrame()
        stage.setObjectName('stage')
        layout = QVBoxLayout(stage)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Top Bar Stage
        top = QHBoxLayout()
        for icon in ['↶', '↷']:
            lbl = QLabel(icon)
            lbl.setStyleSheet('font-size:16px; color:#6d688a;')
            top.addWidget(lbl)
        top.addStretch()
        
        # Botones simples sin estilos inline redundantes
        self.size_btn = self._btn('Tamaño  ▾', click=self._show_resolution_menu)
        top.addWidget(self.size_btn)
        top.addStretch()
        top.addWidget(self._btn('Compartir  ▾'))
        top.addWidget(self._btn('Exportar', 'exportBtn', self.window.export_video))
        layout.addLayout(top)
        # Preview
        preview_row = QHBoxLayout()
        self.preview = PreviewWidget(
            self.window.engine,
            get_resolution=lambda: self.window.project.resolution,
        )
        preview_row.addWidget(self.preview, 1)
        layout.addLayout(preview_row, 1)

        # Slider Progreso
        self.progress_slider = QSlider(Qt.Orientation.Horizontal)
        self.progress_slider.setRange(0, 10000)
        self.progress_slider.setTracking(False)
        self.progress_slider.setFixedHeight(18)
        self.progress_slider.sliderReleased.connect(self.window.seek_to_progress)
        layout.addWidget(self.progress_slider)

        # Transport
        transport = QWidget()
        transport.setFixedHeight(48)
        tr = QHBoxLayout(transport)
        tr.setContentsMargins(8, 2, 8, 2)
        tr.setSpacing(12)

        self.time_label = QLabel('0:00 / 0:00')
        self.time_label.setStyleSheet("color: #b9b4d0; font-size: 11px; font-weight: 600;")
        tr.addWidget(self.time_label); tr.addStretch()

        tr.addWidget(self._btn('−5s', click=lambda: self.window.seek_relative(-5.0), fixed_size=(42, 32)))
        self.play_btn = PlayButton()
        self.play_btn.clicked.connect(self.window.toggle_play)
        tr.addWidget(self.play_btn)
        tr.addWidget(self._btn('+5s', click=lambda: self.window.seek_relative(5.0), fixed_size=(42, 32)))
        
        tr.addStretch()
        tr.addWidget(QLabel('🔊'))
        
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100); self.volume_slider.setValue(80); self.volume_slider.setFixedWidth(100)
        self.volume_slider.valueChanged.connect(self.window._on_volume_changed)
        tr.addWidget(self.volume_slider)
        
        layout.addWidget(transport)
        return stage

    def _build_timeline_container(self):
        tl_container = QFrame()
        self.timeline_container = tl_container
        tl_container.setObjectName('timelineContainer')
        tl_v = QVBoxLayout(tl_container)
        tl_v.setContentsMargins(0, 0, 0, 0)
        tl_v.setSpacing(0)

        tool_bar = QFrame()
        tool_bar.setObjectName('timelineToolbar')
        tool_bar.setFixedHeight(42)
        tool_layout = QHBoxLayout(tool_bar)
        tool_layout.setContentsMargins(12, 4, 12, 4)
        tool_layout.setSpacing(8)

        # Izquierda
        edit_lbl = QLabel('EDIT')
        edit_lbl.setStyleSheet('color: #8f89aa; font-size: 10px; font-weight: 700;')
        tool_layout.addWidget(edit_lbl)
        
        split_btn = self._btn('✂  Split', 'purple', self.window.split_selected_clip, fixed_size=(None, 30))
        split_btn.setToolTip('Split selected clip at playhead (S)')
        tool_layout.addWidget(split_btn)
        
        hint = QLabel('S')
        hint.setStyleSheet('color: #a9a3c2; background: #29243e; border: 1px solid #403958; border-radius: 4px; padding: 3px 8px;')
        tool_layout.addWidget(hint)
        
        tool_layout.addWidget(self._btn('＋ Pista', click=self.window.add_audio_track, fixed_size=(None, 30)))
        tool_layout.addWidget(self._btn('－ Pista', click=self.window.remove_audio_track, fixed_size=(None, 30)))
        
        tool_layout.addStretch()

        # Derecha (Zoom)
        zoom_out = self._btn("−", click=lambda: self.window.timeline.zoom_out() if hasattr(self.window, 'timeline') else None, fixed_size=(32, 26))
        zoom_in = self._btn("+", click=lambda: self.window.timeline.zoom_in() if hasattr(self.window, 'timeline') else None, fixed_size=(32, 26))
        zoom_fit = self._btn("Fit", click=lambda: self.window.timeline.zoom_fit() if hasattr(self.window, 'timeline') else None, fixed_size=(42, 26))
        
        tool_layout.addWidget(zoom_out)
        tool_layout.addWidget(zoom_in)
        tool_layout.addWidget(zoom_fit)

        tl_v.addWidget(tool_bar)
        self.timeline_layout = tl_v
        return tl_container

    def finish_timeline(self):
        if self.timeline_container.parent() is None:
             self.center_layout.addWidget(self.timeline_container, 0)
        
        right_rail = QFrame()
        right_rail.setObjectName("rightRail")
        right_rail.setFixedWidth(64)
        rr_layout = QVBoxLayout(right_rail)
        rr_layout.setContentsMargins(4, 12, 4, 12)
        
        sub_lbl = QLabel("CC\nSubtítulos")
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setStyleSheet("color: #b9b4d0; font-size: 11px;")
        rr_layout.addWidget(sub_lbl)
        rr_layout.addStretch()
        
        self.body_layout.addWidget(right_rail)

    def select_rail(self, key):
        for k, button in self.rail_buttons.items():
            button.setChecked(k == key)
        
        titles = {
            "media": "Mi multimedia", "library": "Biblioteca de contenido",
            "templates": "Plantillas", "text": "Texto", "transitions": "Transiciones",
        }
        indices = {"media": 0, "transitions": 1, "library": 2, "templates": 3, "text": 4}
        
        self.drawer_title.setText(titles.get(key, ""))
        self.stack.setCurrentIndex(indices.get(key, 0)) 
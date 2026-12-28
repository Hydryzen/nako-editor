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
from ui.button_styles import RailButton, PlayButton
from ui.theme_manager import ThemeManager, ThemeDialog
from ui.media_card import MediaCard
from timeline.timecode import fmt_time
from ui.button_styles import RailButton, PlayButton, SeekButton
RESOLUTION_PRESETS = [
    ('360p', (640, 360)),
    ('480p', (854, 480)),
    ('720p', (1280, 720)),
    ('1080p', (1920, 1080)),
    ('1440p', (2560, 1440)),
    ('2160p (4K)', (3840, 2160)),
]

# --- Helpers de Dibujo ---



# --- Componentes Personalizados ---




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
        self.theme_manager = ThemeManager(window)
        self.build()

    def _load_stylesheet(self):
        return self.theme_manager.stylesheet()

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

        # --- Tamaño inicial adaptado al área disponible ---
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail is not None:
            w = min(1600, max(1, int(avail.width() * 0.92)))
            h = min(960, max(1, int(avail.height() * 0.90)))
        else:
            w, h = 1280, 800

        window.resize(w, h)
        if avail is not None:
            window.move(
                avail.x() + max(0, (avail.width() - w) // 2),
                avail.y() + max(0, (avail.height() - h) // 2),
            )

        window.setStyleSheet(self._load_stylesheet())

        central = QWidget()
        window.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1) Top bar
        root.addWidget(self._build_top_bar())

        # 2) Body: rail + drawer + stage (sin timeline)
        body = QWidget()
        body_layout = QHBoxLayout(body)
        body.setMinimumHeight(280)
        self.body_layout = body_layout
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        from PySide6.QtWidgets import QSplitter

        body_layout.addWidget(self._build_rail())

        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.setObjectName("workspaceSplitter")
        workspace.setChildrenCollapsible(False)

        drawer = self._build_drawer()
        center_wrap = self._build_center_area()
        self.center_wrap = center_wrap
        drawer.setMinimumWidth(170)
        drawer.setMaximumWidth(300)
        center_wrap.setMinimumWidth(360)

        workspace.addWidget(drawer)
        workspace.addWidget(center_wrap)
        workspace.setStretchFactor(0, 0)
        workspace.setStretchFactor(1, 1)
        workspace.setHandleWidth(5)

        self.workspace_splitter = workspace
        body_layout.addWidget(workspace, 1)

        # 3) Timeline a ancho completo
        tl_wrap = QWidget()
        tl_wrap_layout = QVBoxLayout(tl_wrap)
        tl_wrap_layout.setContentsMargins(0, 0, 0, 0)
        tl_wrap_layout.setSpacing(0)
        tl_wrap_layout.addWidget(self._build_timeline_container(), 1)
        self.timeline_full_wrap = tl_wrap

        from PySide6.QtWidgets import QSplitter
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setObjectName("mainSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(body)
        splitter.addWidget(tl_wrap)
        splitter.setStretchFactor(0, 65)
        splitter.setStretchFactor(1, 35)
        splitter.setHandleWidth(6)

        usable = max(400, h - 44)
        splitter.setSizes([
            int(usable * 0.65),
            int(usable * 0.35),
        ])
        self.main_splitter = splitter
        root.addWidget(splitter, 1)

        if "media" in self.rail_buttons:
            self.rail_buttons["media"].setChecked(True)
            self.select_rail("media")

    def _open_appearance_dialog(self):
        dialog = ThemeDialog(self.theme_manager, self.window)
        dialog.exec()

    def _build_top_bar(self):
        top_bar = QFrame()
        top_bar.setObjectName('topBar')
        top_bar.setFixedHeight(44)
        layout = QHBoxLayout(top_bar)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(8)

        lbl = QLabel('Nako Editor')
        lbl.setObjectName("editorTitle")
        layout.addWidget(lbl)
        layout.addWidget(self._btn('Nuevo Proyecto', click=self.window.new_project))

        layout.addStretch()
        layout.addWidget(self._btn('Guardar', click=self.window.save_project))
        layout.addWidget(self._btn('Abrir', click=self.window.load_project))
        layout.addWidget(self._btn('Exportar', 'exportBtn', self.window.export_video))

        appearance_btn = QToolButton()
        appearance_btn.setObjectName("appearanceButton")
        appearance_btn.setText("◈")
        appearance_btn.setToolTip("Personalizar apariencia")
        appearance_btn.setFixedSize(30, 30)
        appearance_btn.clicked.connect(self._open_appearance_dialog)
        layout.addWidget(appearance_btn)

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
            ('transitions', 'Transiciones', 'transitions'),
            ('effects', 'Efectos', 'effects')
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
        drawer.setMinimumWidth(180)
        drawer.setMaximumWidth(350)
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.drawer_title = QLabel('Mi multimedia')
        self.drawer_title.setObjectName("drawerTitle")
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
            lbl.setObjectName("developmentLabel")
            l.addWidget(lbl); l.addStretch()
            self.stack.addWidget(w)

        return drawer

    def _build_center_area(self):
        wrap = QWidget()
        wrap.setObjectName("centerArea")
        layout = QVBoxLayout(wrap)
        self.center_layout = layout
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(self._build_stage(), 1)
        return wrap

    def _build_media_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        btn_imp = self._btn('Importar medios', 'importBtn', self.window.add_clip)
        btn_imp.setMinimumHeight(34)

        btn_imp.setGraphicsEffect(None)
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
        layout.addWidget(self.transitions_panel, 1)
        self.trans_combo = QComboBox(); self.trans_combo.addItems(['cross_dissolve', 'crossfade']); self.trans_combo.setVisible(False)
        
        self.trans_dur = self.transitions_panel.duration_spin
        
        btn = self._btn('Aplicar al clip seleccionado', 'purple', self.window.apply_transition)
        layout.addWidget(btn)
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
        stage.setMinimumHeight(260)
        layout = QVBoxLayout(stage)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Top Bar Stage
        top = QHBoxLayout()
        for icon in ['↶', '↷']:
            lbl = QLabel(icon)
            lbl.setObjectName("historyLabel")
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
        self.time_label.setObjectName("timeLabel")
        tr.addWidget(self.time_label); tr.addStretch()

        tr.addStretch()

        self.btn_seek_back = SeekButton(direction='backward')
        self.btn_seek_back.clicked.connect(lambda: self.window.seek_relative(-5.0))
        tr.addWidget(self.btn_seek_back)

        self.play_btn = PlayButton() # Este mantiene su círculo blanco para destacar
        self.play_btn.clicked.connect(self.window.toggle_play)
        tr.addWidget(self.play_btn)

        self.btn_seek_fwd = SeekButton(direction='forward')
        self.btn_seek_fwd.clicked.connect(lambda: self.window.seek_relative(5.0))
        tr.addWidget(self.btn_seek_fwd)
        
        tr.addStretch()      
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
        tl_container.setMinimumHeight(180)
        tl_v = QVBoxLayout(tl_container)
        tl_v.setContentsMargins(0, 0, 0, 0)
        tl_v.setSpacing(0)

        tool_bar = QFrame()
        tool_bar.setObjectName('timelineToolbar')
        tool_bar.setFixedHeight(38)
        tool_layout = QHBoxLayout(tool_bar)
        tool_layout.setContentsMargins(10, 2, 10, 2)
        tool_layout.setSpacing(6)

        edit_lbl = QLabel('EDIT')
        edit_lbl.setObjectName("editLabel")
        tool_layout.addWidget(edit_lbl)

        split_btn = self._btn('Split', 'purple', self.window.split_selected_clip, fixed_size=(None, 28))
        split_btn.setToolTip('Split selected clip at playhead (S)')
        tool_layout.addWidget(split_btn)

        hint = QLabel('S')
        hint.setObjectName("shortcutHint")
        tool_layout.addWidget(hint)

        tool_layout.addWidget(self._btn('\uFF0B Pista', click=self.window.add_audio_track, fixed_size=(None, 28)))
        tool_layout.addWidget(self._btn('\uFF0D Pista', click=self.window.remove_audio_track, fixed_size=(None, 28)))

        tool_layout.addStretch()

        zoom_out = self._btn("-", click=lambda: self.window.timeline.zoom_out() if hasattr(self.window, 'timeline') else None, fixed_size=(30, 24))
        zoom_in  = self._btn("+",  click=lambda: self.window.timeline.zoom_in()  if hasattr(self.window, 'timeline') else None, fixed_size=(30, 24))
        zoom_fit = self._btn("Fit",click=lambda: self.window.timeline.zoom_fit() if hasattr(self.window, 'timeline') else None, fixed_size=(40, 24))

        tool_layout.addWidget(zoom_out)
        tool_layout.addWidget(zoom_in)
        tool_layout.addWidget(zoom_fit)

        tl_v.addWidget(tool_bar)
        self.timeline_layout = tl_v
        return tl_container

    def finish_timeline(self):
        if getattr(self, "_right_rail_added", False):
            return
        right_rail = QFrame()
        right_rail.setObjectName("rightRail")
        right_rail.setMinimumWidth(150)
        right_rail.setMaximumWidth(280)
        rr_layout = QVBoxLayout(right_rail)
        rr_layout.setContentsMargins(4, 12, 4, 12)
        sub_lbl = QLabel("Subtítulos")
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setObjectName("subtitleLabel")
        rr_layout.addWidget(sub_lbl)
        rr_layout.addStretch()
        self.workspace_splitter.addWidget(right_rail)

        right_index = self.workspace_splitter.indexOf(right_rail)
        self.workspace_splitter.setCollapsible(right_index, True)
        self.workspace_splitter.setStretchFactor(right_index, 0)
        self.workspace_splitter.setHandleWidth(5)

        workspace_width = self.workspace_splitter.width()

        drawer_width = min(250, max(170, int(workspace_width * 0.22)))
        right_width = 180
        center_width = max(
            360,
            workspace_width - drawer_width - right_width
        )

        self.workspace_splitter.setSizes([
            drawer_width,
            center_width,
            right_width,
        ])

        self._right_rail_added = True

    def select_rail(self, key):
        for k, button in self.rail_buttons.items():
            button.setChecked(k == key)
        
        titles = {
            "media": "Mi multimedia", "library": "Biblioteca de contenido",
            "templates": "Plantillas", "text": "Texto", "transitions": "Transiciones",
            "effects": "Efectos",
        }
        indices = {"media": 0, "transitions": 1, "library": 2, "templates": 3, "text": 4}
        
        indices["effects"] = getattr(self, "effects_page", 0)
        self.drawer_title.setText(titles.get(key, ""))
        self.stack.setCurrentIndex(indices.get(key, 0)) 





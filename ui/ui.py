import os

from PySide6.QtCore import Qt, QRectF, QPointF, QMimeData
from PySide6.QtGui import QDrag
from PySide6.QtGui import (
    QPen, QColor, QPainter, QFont, QPainterPath, QPolygonF
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QStackedWidget, QToolButton, QCheckBox,
    QScrollArea, QGridLayout, QComboBox, QDoubleSpinBox,
    QSlider, QSizePolicy
)
from PySide6.QtMultimediaWidgets import QVideoWidget

from media.media import get_thumb, PreviewWidget
from timeline.timecode import fmt_time


def draw_icon(painter: QPainter, kind: str, cx: float, cy: float, col: QColor):
    pen = QPen(col, 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "media":
        p = QPainterPath()
        p.moveTo(cx - 11, cy - 6)
        p.lineTo(cx - 4, cy - 6)
        p.lineTo(cx - 1, cy - 3)
        p.lineTo(cx + 11, cy - 3)
        p.lineTo(cx + 11, cy + 8)
        p.lineTo(cx - 11, cy + 8)
        p.closeSubpath()
        painter.drawPath(p)

    elif kind == "library":
        painter.drawRoundedRect(QRectF(cx - 11, cy - 7, 9, 14), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(cx - 1, cy - 7, 9, 14), 1.5, 1.5)
        painter.drawLine(QPointF(cx - 9, cy + 3), QPointF(cx - 4, cy + 3))
        painter.drawLine(QPointF(cx + 1, cy + 3), QPointF(cx + 6, cy + 3))

    elif kind == "templates":
        painter.drawRoundedRect(QRectF(cx - 11, cy - 7, 10, 7), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(cx + 1, cy - 7, 10, 7), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(cx - 11, cy + 1, 10, 7), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(cx + 1, cy + 1, 10, 7), 1.5, 1.5)

    elif kind == "text":
        painter.drawLine(QPointF(cx - 10, cy - 5), QPointF(cx + 10, cy - 5))
        painter.drawLine(QPointF(cx, cy - 5), QPointF(cx, cy + 8))

    elif kind == "transitions":
        p1 = QPolygonF([
            QPointF(cx - 11, cy - 6), QPointF(cx - 11, cy + 7), QPointF(cx - 1, cy + 0.5)
        ])
        p2 = QPolygonF([
            QPointF(cx + 11, cy - 6), QPointF(cx + 11, cy + 7), QPointF(cx + 1, cy + 0.5)
        ])
        painter.drawPolygon(p1)
        painter.drawPolygon(p2)

class RailButton(QToolButton):
    def __init__(self, icon_kind: str, label: str):
        super().__init__()
        self.icon_kind = icon_kind
        self.setText(label)
        self.setCheckable(True)
        self.setFixedSize(76, 74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("""
            QToolButton {
                background: transparent;
                border: 1px solid transparent;
                color: #b9b4d0;
                font-size: 11px;
            }
            QToolButton:hover {
                background: #1d1935;
                border: 1px solid #2c264a;
                border-radius: 8px;
            }
            QToolButton:checked {
                background: #221d3e;
                border: 1px solid #4c3b8f;
                border-radius: 8px;
                color: #ffffff;
            }
        """)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx = w / 2
        col = QColor("#ffffff") if self.isChecked() else QColor("#b9b4d0")
        draw_icon(painter, self.icon_kind, cx, 24, col)

        painter.setPen(QPen(col))
        painter.setFont(QFont("Segoe UI", 8))
        rect = QRectF(2, 40, w - 4, 32)
        painter.drawText(rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self.text())

class PlayButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._playing = False
        self.setStyleSheet("background: transparent; border: none;")

    def set_playing(self, playing: bool):
        if self._playing == playing:
            return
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
            poly = QPolygonF([
                QPointF(13, 10), QPointF(13, 24), QPointF(24, 17)
            ])
            p.drawPolygon(poly)


class MediaCard(QFrame):
    def __init__(self, path: str, duration: float, on_add, on_select):
        super().__init__()

        self.path = path
        self.on_add = on_add
        self.on_select = on_select
        self.selected = False

        self.setFixedSize(106, 118)

        self.setStyleSheet("""
            MediaCard {
                background: #201c36;
                border: 1px solid #2f2950;
                border-radius: 6px;
            }

            MediaCard:hover {
                background: #2d2549;
                border: 1px solid #7251a8;
            }
        """)

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(3)

        self.thumb_label = QLabel()
        self.thumb_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )   
        self.thumb_label.setFixedSize(98, 56)
        self.thumb_label.setStyleSheet(
            "border-radius: 4px; background: #0b0914; border: none;"
        )
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        pix = get_thumb(path, 0.5, 98, 56)

        if not pix.isNull():
            self.thumb_label.setPixmap(pix.scaled(
                98, 56,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            ))

        name = os.path.basename(path)
        short = name if len(name) <= 13 else name[:11] + "..."

        self.name_label = QLabel(short)
        self.name_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self.name_label.setStyleSheet(
            "color: #c8c4dc; font-size: 10px; border: none;"
        )

        self.dur_label = QLabel(fmt_time(duration))
        self.dur_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self.dur_label.setStyleSheet(
            "color: #9b6bff; font-size: 10px; font-weight: 600; border: none;"
        )

        v.addWidget(self.thumb_label)
        v.addWidget(self.name_label)
        v.addWidget(self.dur_label)

    def set_selected(self, selected):
        self.selected = selected

        if selected:
            self.setStyleSheet("""
                MediaCard {
                    background: #38275c;
                    border: 2px solid #a855f7;
                    border-radius: 6px;
                }
            """)
        else:
            self.setStyleSheet("""
                MediaCard {
                    background: #201c36;
                    border: 1px solid #2f2950;
                    border-radius: 6px;
                }

                MediaCard:hover {
                    background: #2d2549;
                    border: 1px solid #7251a8;
                }
            """)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_select(self)
            self._drag_start = event.position().toPoint()
            self.setFocus()

            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return

        if not hasattr(self, "_drag_start"):
            return

        distance = (
            event.position().toPoint() - self._drag_start
        ).manhattanLength()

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

class EditorUI:
    def __init__(self, window):
        self.window = window
        self.selected_media = None

        

        self.build()

    def select_media(self, card):

        if self.selected_media is not None:
            self.selected_media.set_selected(False)

        self.selected_media = card
        card.set_selected(True)


    def deselect_media(self):
        if self.selected_media is not None:
            self.selected_media.set_selected(False)
            self.selected_media = None

    def build(self):
        window = self.window
        window.setWindowTitle('Video Project 4')

        window.resize(1450, 900)

        window.setStyleSheet("\n            QMainWindow { background: #0f0d1a; }\n            QWidget { color: #e6e2f5; font-family: 'Segoe UI'; font-size: 12px; }\n            QPushButton {\n                background: #221e38;\n                border: 1px solid #343052;\n                border-radius: 6px;\n                padding: 6px 12px;\n                color: #e6e2f5;\n            }\n            QPushButton:hover { background: #2d2850; }\n            QPushButton#purple {\n                background: #7c3aed;\n                border: 1px solid #8b5cf6;\n                font-weight: 600;\n            }\n            QPushButton#purple:hover { background: #8b5cf6; }\n            QPushButton#exportBtn {\n                background: #7c3aed;\n                border: 1px solid #9b6bff;\n                border-radius: 6px;\n                padding: 6px 16px;\n                font-weight: 600;\n            }\n            QFrame#topBar {\n                background: #141224;\n                border-bottom: 1px solid #23203a;\n            }\n            QFrame#rail {\n                background: #121020;\n                border-right: 1px solid #221e38;\n            }\n            QFrame#drawer {\n                background: #19162b;\n                border-right: 1px solid #262140;\n            }\n            QFrame#stage {\n                background: #121020;\n                border: 1px solid #221e38;\n            }\n            QFrame#timelineContainer {\n                background: #171526;\n                border-top: 1px solid #262140;\n            }\n            QFrame#rightRail {\n                background: #121020;\n                border-left: 1px solid #221e38;\n            }\n            QComboBox, QDoubleSpinBox {\n                background: #201c36;\n                border: 1px solid #322d52;\n                border-radius: 5px;\n                padding: 3px;\n            }\n            QScrollArea { border: none; background: transparent; }\n        ")
        central = QWidget()

        window.setCentralWidget(central)

        root = QVBoxLayout(central)

        root.setContentsMargins(0, 0, 0, 0)

        root.setSpacing(0)

        top_bar = QFrame()

        top_bar.setObjectName('topBar')

        top_bar.setFixedHeight(48)

        top_layout = QHBoxLayout(top_bar)

        top_layout.setContentsMargins(12, 6, 12, 6)

        top_layout.setSpacing(10)

        app_name = QLabel('Clipchamp Local')

        app_name.setStyleSheet('font-size: 14px; font-weight: 700; color: #ffffff;')

        top_layout.addWidget(app_name)

        proj_title = QPushButton('Video Project 4  ▾')

        proj_title.setStyleSheet('background: #1e1a33; border: 1px solid #2e2950; padding: 4px 10px; border-radius: 5px;')

        top_layout.addWidget(proj_title)

        top_layout.addStretch()

        btn_save = QPushButton('Guardar')

        btn_save.clicked.connect(window.save_project)

        btn_load = QPushButton('Abrir')

        btn_load.clicked.connect(window.load_project)

        top_layout.addWidget(btn_save)

        top_layout.addWidget(btn_load)

        avatar = QLabel('FI')

        avatar.setFixedSize(28, 28)

        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)

        avatar.setStyleSheet('background: #2e2950; border: 1px solid #3b3566; border-radius: 14px; font-weight: bold; color: white;')

        top_layout.addWidget(avatar)

        root.addWidget(top_bar)

        body = QWidget()

        body_layout = QHBoxLayout(body)
        self.body_layout = body_layout

        body_layout.setContentsMargins(0, 0, 0, 0)

        body_layout.setSpacing(0)

        root.addWidget(body, 1)

        rail = QFrame()

        rail.setObjectName('rail')

        rail.setFixedWidth(78)

        rail_layout = QVBoxLayout(rail)

        rail_layout.setContentsMargins(2, 8, 2, 8)

        rail_layout.setSpacing(4)

        self.rail_buttons = {}

        defs = [('media', 'Mi multimedia', 'media'), ('library', 'Biblioteca', 'library'), ('templates', 'Plantillas', 'templates'), ('text', 'Texto', 'text'), ('transitions', 'Transiciones', 'transitions')]

        for key, label, kind in defs:
            rb = RailButton(kind, label)
            rb.clicked.connect(lambda checked, k=key: self.select_rail(k))
            rail_layout.addWidget(rb)
            self.rail_buttons[key] = rb

        rail_layout.addStretch()

        body_layout.addWidget(rail)

        drawer = QFrame()

        drawer.setObjectName('drawer')

        drawer.setFixedWidth(250)

        drawer_layout = QVBoxLayout(drawer)

        drawer_layout.setContentsMargins(12, 12, 12, 12)

        drawer_layout.setSpacing(8)

        header_row = QHBoxLayout()

        self.drawer_title = QLabel('Mi multimedia')

        self.drawer_title.setStyleSheet('font-size: 14px; font-weight: 600; color: white;')

        header_row.addWidget(self.drawer_title)

        header_row.addStretch()

        drawer_layout.addLayout(header_row)

        self.stack = QStackedWidget()

        drawer_layout.addWidget(self.stack, 1)

        media_panel = QWidget()

        media_v = QVBoxLayout(media_panel)

        media_v.setContentsMargins(0, 0, 0, 0)

        media_v.setSpacing(8)

        import_row = QHBoxLayout()

        btn_import = QPushButton('Importar medios')

        btn_import.setObjectName('purple')

        btn_import.setMinimumHeight(34)

        btn_import.clicked.connect(window.add_clip)

        arrow_btn = QPushButton('▾')

        arrow_btn.setObjectName('purple')

        arrow_btn.setFixedWidth(28)

        arrow_btn.setMinimumHeight(34)

        arrow_btn.clicked.connect(window.add_clip_manual)

        import_row.addWidget(btn_import, 1)

        import_row.addWidget(arrow_btn)

        media_v.addLayout(import_row)

        tools_row = QHBoxLayout()

        chk = QCheckBox()

        chk.setStyleSheet('QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #4b4570; border-radius: 3px; background: #1a1730; }')

        tools_row.addWidget(chk)

        tools_row.addStretch()

        media_v.addLayout(tools_row)

        self.media_scroll = QScrollArea()

        self.media_scroll.setWidgetResizable(True)

        self.media_grid_container = MediaGridContainer(
          self.deselect_media
        )

        self.media_grid = QGridLayout(self.media_grid_container)

        self.media_grid.setContentsMargins(0, 0, 0, 0)

        self.media_grid.setSpacing(8)

        self.media_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        self.media_scroll.setWidget(self.media_grid_container)

        media_v.addWidget(self.media_scroll, 1)

        self.stack.addWidget(media_panel)

        trans_panel = QWidget()

        trans_v = QVBoxLayout(trans_panel)

        trans_v.setContentsMargins(0, 0, 0, 0)

        trans_v.setSpacing(8)

        trans_v.addWidget(QLabel('Tipo de transición:'))

        self.trans_combo = QComboBox()

        self.trans_combo.addItems(['fade'])

        trans_v.addWidget(self.trans_combo)

        trans_v.addWidget(QLabel('Duración (s):'))

        self.trans_dur = QDoubleSpinBox()

        self.trans_dur.setRange(0.1, 5.0)

        self.trans_dur.setValue(0.5)

        trans_v.addWidget(self.trans_dur)

        btn_apply = QPushButton('Aplicar al clip seleccionado')

        btn_apply.setObjectName('purple')

        btn_apply.clicked.connect(window.apply_transition)

        trans_v.addWidget(btn_apply)

        trans_v.addStretch()

        self.stack.addWidget(trans_panel)

        for _ in range(3):
            w = QWidget()
            l = QVBoxLayout(w)
            lbl = QLabel('Sección en desarrollo')
            lbl.setStyleSheet('color: #8f89ad;')
            l.addWidget(lbl)
            l.addStretch()
            self.stack.addWidget(w)

        body_layout.addWidget(drawer)

        center_wrap = QWidget()
        self.center_wrap = center_wrap

        center_v = QVBoxLayout(center_wrap)
        self.center_layout = center_v

        center_v.setContentsMargins(10, 10, 10, 10)

        center_v.setSpacing(10)

        stage = QFrame()

        stage.setObjectName('stage')

        stage_v = QVBoxLayout(stage)

        stage_v.setContentsMargins(12, 10, 12, 10)

        stage_v.setSpacing(8)

        stage_top = QHBoxLayout()

        undo = QLabel('↶')

        redo = QLabel('↷')

        undo.setStyleSheet('font-size:16px; color:#6d688a;')

        redo.setStyleSheet('font-size:16px; color:#6d688a;')

        stage_top.addWidget(undo)

        stage_top.addWidget(redo)

        stage_top.addStretch()

        size_btn = QPushButton('Tamaño  ▾')

        size_btn.setStyleSheet('background: #221e38; border: 1px solid #322d52; padding: 5px 10px; border-radius: 6px;')

        stage_top.addWidget(size_btn)

        stage_top.addStretch()

        share_btn = QPushButton('Compartir  ▾')

        share_btn.setStyleSheet('background: #221e38; border: 1px solid #322d52; padding: 5px 10px; border-radius: 6px;')

        stage_top.addWidget(share_btn)

        btn_export = QPushButton('Exportar')

        btn_export.setObjectName('exportBtn')

        btn_export.clicked.connect(window.export_video)

        stage_top.addWidget(btn_export)

        stage_v.addLayout(stage_top)

        preview_row = QHBoxLayout()

        preview_row.addStretch()

        self.preview = QVideoWidget()

        self.preview.setAspectRatioMode(
            Qt.AspectRatioMode.KeepAspectRatio
        )

        self.image_preview = PreviewWidget()

        self.preview_stack = QStackedWidget()

        self.preview_stack.setMinimumSize(320, 180)

        self.preview_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        self.preview_stack.setStyleSheet("""
            background-color: #000000;
            border: 1px solid #262140;
            border-radius: 8px;
        """)

        self.preview_stack.addWidget(self.preview)
        self.preview_stack.addWidget(self.image_preview)

        self.preview_stack.setCurrentWidget(self.preview)

        preview_row.addWidget(
            self.preview_stack,
            0,
            Qt.AlignmentFlag.AlignCenter
        )
        preview_row.addStretch()

        stage_v.addLayout(preview_row, 1)

        # Playback progress bar
        self.progress_slider = QSlider(Qt.Orientation.Horizontal)
        self.progress_slider.setRange(0, 10000)
        self.progress_slider.setValue(0)
        self.progress_slider.setTracking(False)
        self.progress_slider.setFixedHeight(18)

        self.progress_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #302b45;
                height: 5px;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #9b6bff;
                height: 5px;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #ffffff;
                border: 2px solid #9b6bff;
                width: 12px;
                height: 12px;
                margin: -5px 0;
                border-radius: 7px;
            }
        """)

        self.progress_slider.sliderReleased.connect(
            window.seek_to_progress
        )

        stage_v.addWidget(self.progress_slider)

        # Playback controls
        transport = QWidget()
        transport.setFixedHeight(48)

        tr_layout = QHBoxLayout(transport)
        tr_layout.setContentsMargins(8, 2, 8, 2)
        tr_layout.setSpacing(12)

        # Tiempo actual
        self.time_label = QLabel('0:00 / 0:00')
        self.time_label.setStyleSheet("""
            color: #b9b4d0;
            font-size: 11px;
            font-weight: 600;
        """)

        tr_layout.addWidget(self.time_label)

        tr_layout.addStretch()

        # Retroceso
        back5 = QPushButton('−5s')
        back5.setFixedSize(42, 32)
        back5.setToolTip('Retroceder 5 segundos')
        back5.clicked.connect(lambda: window.seek_relative(-5.0))

        # Reproducción
        play_btn = PlayButton()
        play_btn.clicked.connect(window.toggle_play)
        self.play_btn = play_btn

        # Avance
        fwd5 = QPushButton('+5s')
        fwd5.setFixedSize(42, 32)
        fwd5.setToolTip('Avanzar 5 segundos')
        fwd5.clicked.connect(lambda: window.seek_relative(5.0))

        tr_layout.addWidget(back5)
        tr_layout.addWidget(play_btn)
        tr_layout.addWidget(fwd5)

        tr_layout.addStretch()

        # Volumen
        vol_label = QLabel('🔊')
        vol_label.setStyleSheet('font-size: 14px; color: #b9b4d0;')

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(100)

        self.volume_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #2a2540;
                height: 4px;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #7c3aed;
                height: 4px;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #ffffff;
                border: 2px solid #9b6bff;
                width: 11px;
                height: 11px;
                margin: -5px 0;
                border-radius: 6px;
            }
        """)

        self.volume_slider.valueChanged.connect(window._on_volume_changed)

        tr_layout.addWidget(vol_label)
        tr_layout.addWidget(self.volume_slider)

        stage_v.addWidget(transport)

        center_v.addWidget(stage, 1)

        tl_container = QFrame()
        self.timeline_container = tl_container

        tl_container.setObjectName('timelineContainer')

        tl_v = QVBoxLayout(tl_container)

        tl_v.setContentsMargins(0, 0, 0, 0)

        tl_v.setSpacing(0)

        tool_bar = QFrame()

        tool_bar.setObjectName('timelineToolbar')

        tool_bar.setFixedHeight(42)

        tool_bar.setStyleSheet('\n            QFrame#timelineToolbar {\n                background: #171426;\n                border-bottom: 1px solid #343052;\n            }\n        ')

        tool_layout = QHBoxLayout(tool_bar)

        tool_layout.setContentsMargins(12, 4, 12, 4)

        tool_layout.setSpacing(8)

        edit_label = QLabel('EDIT')

        edit_label.setStyleSheet('color: #8f89aa; font-size: 10px; font-weight: 700;')

        split_btn = QPushButton('✂  Split')

        split_btn.setObjectName('purple')

        split_btn.setFixedHeight(30)

        split_btn.setToolTip('Split selected clip at playhead (S)')

        split_btn.clicked.connect(window.split_selected_clip)

        shortcut_hint = QLabel('S')

        shortcut_hint.setStyleSheet('\n            color: #a9a3c2;\n            background: #29243e;\n            border: 1px solid #403958;\n            border-radius: 4px;\n            padding: 3px 8px;\n        ')

        add_track_btn = QPushButton('＋ Pista')

        add_track_btn.setFixedHeight(30)

        add_track_btn.setToolTip('Añadir una pista de audio vacía')

        add_track_btn.clicked.connect(window.add_audio_track)

        del_track_btn = QPushButton('－ Pista')

        del_track_btn.setFixedHeight(30)

        del_track_btn.setToolTip('Eliminar la última pista de audio si está vacía')

        del_track_btn.clicked.connect(window.remove_audio_track)

        tool_layout.addWidget(edit_label)

        tool_layout.addWidget(split_btn)

        tool_layout.addWidget(shortcut_hint)

        tool_layout.addWidget(add_track_btn)

        tool_layout.addWidget(del_track_btn)

        tool_layout.addStretch()

        tl_v.addWidget(tool_bar)

        self.timeline_layout = tl_v

        self.rail_buttons["media"].setChecked(True)
        self.select_rail("media")

    def finish_timeline(self):
        """Completa la interfaz despu?s de insertar el widget TimelineView."""

        zoom_bar = QWidget()
        zoom_bar.setFixedHeight(32)

        zb = QHBoxLayout(zoom_bar)
        zb.setContentsMargins(12, 2, 12, 2)
        zb.addStretch()

        zoom_out = QPushButton("−")
        zoom_out.setFixedSize(32, 26)
        zoom_out.setToolTip("Alejar la línea de tiempo")
        zoom_out.clicked.connect(self.window.timeline.zoom_out)

        zoom_in = QPushButton("+")
        zoom_in.setFixedSize(32, 26)
        zoom_in.setToolTip("Acercar la línea de tiempo")
        zoom_in.clicked.connect(self.window.timeline.zoom_in)

        zoom_fit = QPushButton("Fit")
        zoom_fit.setFixedSize(42, 26)
        zoom_fit.setToolTip("Ajustar todo el proyecto")
        zoom_fit.clicked.connect(self.window.timeline.zoom_fit)

        zb.addWidget(zoom_out)
        zb.addWidget(zoom_in)
        zb.addWidget(zoom_fit)
        self.timeline_layout.addWidget(zoom_bar)
        self.center_layout.addWidget(self.timeline_container, 0)
        self.body_layout.addWidget(self.center_wrap, 1)

        right_rail = QFrame()
        right_rail.setObjectName("rightRail")
        right_rail.setFixedWidth(64)

        rr_layout = QVBoxLayout(right_rail)
        rr_layout.setContentsMargins(4, 12, 4, 12)

        sub_lbl = QLabel("CC\\nSubt?tulos")
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setStyleSheet("color: #b9b4d0; font-size: 11px;")

        rr_layout.addWidget(sub_lbl)
        rr_layout.addStretch()


        self.body_layout.addWidget(right_rail)

    def select_rail(self, key):
        for k, button in self.rail_buttons.items():
            button.setChecked(k == key)

        titles = {
            "media": "Mi multimedia",
            "library": "Biblioteca de contenido",
            "templates": "Plantillas",
            "text": "Texto",
            "transitions": "Transiciones",
        }

        indices = {
            "media": 0,
            "transitions": 1,
            "library": 2,
            "templates": 3,
            "text": 4
        }

        self.drawer_title.setText(titles.get(key, ""))
        self.stack.setCurrentIndex(indices.get(key, 0))
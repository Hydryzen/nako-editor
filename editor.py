from clips import Clip, AudioClip, Project, ClipItem, AudioBlockItem
from transitions import TransitionItem
from timeline import TimelineView, fmt_time, PPS_DEFAULT, RULER_H, TRACK_Y, CLIP_H, AUDIO_Y, AUDIO_H
from media import probe_info, get_thumb, get_thumb_async, PreviewWidget, _thumb_cache, _thumb_pending
from export import export_project
import sys
import json
import uuid
import subprocess
import shutil
import os
from dataclasses import dataclass, asdict, field
from typing import List, Optional, Tuple
import cv2
from PySide6.QtCore import (
    Qt, QRectF, QPointF, QTimer, QUrl,
    QObject, QRunnable, QThreadPool, Signal, Slot
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtGui import (
    QImage, QPixmap, QPen, QBrush, QColor, QPainter, QFont, QPainterPath,
    QPolygonF, QShortcut, QKeySequence
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog,
    QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsLineItem,
    QMessageBox, QComboBox, QDoubleSpinBox, QInputDialog,
    QFrame, QSizePolicy, QStackedWidget, QToolButton, QCheckBox,
    QScrollArea, QGridLayout, QMenu, QSlider  # NUEVO: QSlider para volumen
)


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
    def __init__(self, path: str, duration: float, on_add):
        super().__init__()
        self.path = path
        self.on_add = on_add
        self.setFixedSize(106, 118)
        self.setStyleSheet("""
            QFrame {
                background: #201c36;
                border: 1px solid #2f2950;
                border-radius: 6px;
            }
        """)
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(3)

        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(98, 56)
        self.thumb_label.setStyleSheet("border-radius: 4px; background: #0b0914; border: none;")
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = get_thumb(path, 0.5, 98, 56)
        if not pix.isNull():
            self.thumb_label.setPixmap(pix.scaled(
                98, 56, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            ))

        name = os.path.basename(path)
        short = name if len(name) <= 13 else name[:11] + "..."
        self.name_label = QLabel(short)
        self.name_label.setStyleSheet("color: #c8c4dc; font-size: 10px; border: none;")

        self.dur_label = QLabel(fmt_time(duration))
        self.dur_label.setStyleSheet("color: #9b6bff; font-size: 10px; font-weight: 600; border: none;")

        v.addWidget(self.thumb_label)
        v.addWidget(self.name_label)
        v.addWidget(self.dur_label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_add(self.path)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Project 4")
        self.resize(1450, 900)
        self.setStyleSheet("""
            QMainWindow { background: #0f0d1a; }
            QWidget { color: #e6e2f5; font-family: 'Segoe UI'; font-size: 12px; }
            QPushButton {
                background: #221e38;
                border: 1px solid #343052;
                border-radius: 6px;
                padding: 6px 12px;
                color: #e6e2f5;
            }
            QPushButton:hover { background: #2d2850; }
            QPushButton#purple {
                background: #7c3aed;
                border: 1px solid #8b5cf6;
                font-weight: 600;
            }
            QPushButton#purple:hover { background: #8b5cf6; }
            QPushButton#exportBtn {
                background: #7c3aed;
                border: 1px solid #9b6bff;
                border-radius: 6px;
                padding: 6px 16px;
                font-weight: 600;
            }
            QFrame#topBar {
                background: #141224;
                border-bottom: 1px solid #23203a;
            }
            QFrame#rail {
                background: #121020;
                border-right: 1px solid #221e38;
            }
            QFrame#drawer {
                background: #19162b;
                border-right: 1px solid #262140;
            }
            QFrame#stage {
                background: #121020;
                border: 1px solid #221e38;
            }
            QFrame#timelineContainer {
                background: #171526;
                border-top: 1px solid #262140;
            }
            QFrame#rightRail {
                background: #121020;
                border-left: 1px solid #221e38;
            }
            QComboBox, QDoubleSpinBox {
                background: #201c36;
                border: 1px solid #322d52;
                border-radius: 5px;
                padding: 3px;
            }
            QScrollArea { border: none; background: transparent; }
        """)
        self.project = Project()
        self.is_playing = False

        # NUEVO: estado para manejar carga asíncrona del media
        self._pending_seek: Optional[Tuple[int, bool]] = None
        self._loading_source = False

        # NUEVO: caché de probe_info
        self._probe_cache: dict[str, Tuple[float, str]] = {}

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # TOP BAR
        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(48)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(12, 6, 12, 6)
        top_layout.setSpacing(10)

        app_name = QLabel("Clipchamp Local")
        app_name.setStyleSheet("font-size: 14px; font-weight: 700; color: #ffffff;")
        top_layout.addWidget(app_name)

        proj_title = QPushButton("Video Project 4  ▾")
        proj_title.setStyleSheet("background: #1e1a33; border: 1px solid #2e2950; padding: 4px 10px; border-radius: 5px;")
        top_layout.addWidget(proj_title)

        top_layout.addStretch()

        btn_save = QPushButton("Guardar")
        btn_save.clicked.connect(self.save_project)
        btn_load = QPushButton("Abrir")
        btn_load.clicked.connect(self.load_project)
        top_layout.addWidget(btn_save)
        top_layout.addWidget(btn_load)

        avatar = QLabel("FI")
        avatar.setFixedSize(28, 28)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet("background: #2e2950; border: 1px solid #3b3566; border-radius: 14px; font-weight: bold; color: white;")
        top_layout.addWidget(avatar)

        root.addWidget(top_bar)

        # BODY
        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root.addWidget(body, 1)

        # LEFT RAIL
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(78)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(2, 8, 2, 8)
        rail_layout.setSpacing(4)

        self.rail_buttons = {}
        defs = [
            ("media", "Mi multimedia", "media"),
            ("library", "Biblioteca", "library"),
            ("templates", "Plantillas", "templates"),
            ("text", "Texto", "text"),
            ("transitions", "Transiciones", "transitions"),
        ]
        for key, label, kind in defs:
            rb = RailButton(kind, label)
            rb.clicked.connect(lambda checked, k=key: self.select_rail(k))
            rail_layout.addWidget(rb)
            self.rail_buttons[key] = rb
        rail_layout.addStretch()
        body_layout.addWidget(rail)

        # DRAWER
        drawer = QFrame()
        drawer.setObjectName("drawer")
        drawer.setFixedWidth(250)
        drawer_layout = QVBoxLayout(drawer)
        drawer_layout.setContentsMargins(12, 12, 12, 12)
        drawer_layout.setSpacing(8)

        header_row = QHBoxLayout()
        self.drawer_title = QLabel("Mi multimedia")
        self.drawer_title.setStyleSheet("font-size: 14px; font-weight: 600; color: white;")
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
        btn_import = QPushButton("Importar medios")
        btn_import.setObjectName("purple")
        btn_import.setMinimumHeight(34)
        btn_import.clicked.connect(self.add_clip)
        arrow_btn = QPushButton("▾")
        arrow_btn.setObjectName("purple")
        arrow_btn.setFixedWidth(28)
        arrow_btn.setMinimumHeight(34)
        arrow_btn.clicked.connect(self.add_clip_manual)
        import_row.addWidget(btn_import, 1)
        import_row.addWidget(arrow_btn)
        media_v.addLayout(import_row)

        tools_row = QHBoxLayout()
        chk = QCheckBox()
        chk.setStyleSheet("QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #4b4570; border-radius: 3px; background: #1a1730; }")
        tools_row.addWidget(chk)
        tools_row.addStretch()
        media_v.addLayout(tools_row)

        self.media_scroll = QScrollArea()
        self.media_scroll.setWidgetResizable(True)
        self.media_grid_container = QWidget()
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
        trans_v.addWidget(QLabel("Tipo de transición:"))
        self.trans_combo = QComboBox()
        self.trans_combo.addItems(["fade"])
        trans_v.addWidget(self.trans_combo)
        trans_v.addWidget(QLabel("Duración (s):"))
        self.trans_dur = QDoubleSpinBox()
        self.trans_dur.setRange(0.1, 5.0)
        self.trans_dur.setValue(0.5)
        trans_v.addWidget(self.trans_dur)
        btn_apply = QPushButton("Aplicar al clip seleccionado")
        btn_apply.setObjectName("purple")
        btn_apply.clicked.connect(self.apply_transition)
        trans_v.addWidget(btn_apply)
        trans_v.addStretch()
        self.stack.addWidget(trans_panel)

        for _ in range(3):
            w = QWidget()
            l = QVBoxLayout(w)
            lbl = QLabel("Sección en desarrollo")
            lbl.setStyleSheet("color: #8f89ad;")
            l.addWidget(lbl)
            l.addStretch()
            self.stack.addWidget(w)

        body_layout.addWidget(drawer)

        # CENTER + TIMELINE
        center_wrap = QWidget()
        center_v = QVBoxLayout(center_wrap)
        center_v.setContentsMargins(10, 10, 10, 10)
        center_v.setSpacing(10)

        stage = QFrame()
        stage.setObjectName("stage")
        stage_v = QVBoxLayout(stage)
        stage_v.setContentsMargins(12, 10, 12, 10)
        stage_v.setSpacing(8)

        stage_top = QHBoxLayout()
        undo = QLabel("↶")
        redo = QLabel("↷")
        undo.setStyleSheet("font-size:16px; color:#6d688a;")
        redo.setStyleSheet("font-size:16px; color:#6d688a;")
        stage_top.addWidget(undo)
        stage_top.addWidget(redo)
        stage_top.addStretch()

        size_btn = QPushButton("Tamaño  ▾")
        size_btn.setStyleSheet("background: #221e38; border: 1px solid #322d52; padding: 5px 10px; border-radius: 6px;")
        stage_top.addWidget(size_btn)
        stage_top.addStretch()

        share_btn = QPushButton("Compartir  ▾")
        share_btn.setStyleSheet("background: #221e38; border: 1px solid #322d52; padding: 5px 10px; border-radius: 6px;")
        stage_top.addWidget(share_btn)

        btn_export = QPushButton("Exportar")
        btn_export.setObjectName("exportBtn")
        btn_export.clicked.connect(self.export_video)
        stage_top.addWidget(btn_export)

        stage_v.addLayout(stage_top)

        preview_row = QHBoxLayout()
        preview_row.addStretch()
        self.preview = QVideoWidget()
        self.preview.setMinimumSize(320, 180)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )
        self.preview.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.preview.setStyleSheet("""
        background-color: #000000;
        border: 1px solid #262140;
        border-radius: 8px;
        """)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self._active_clip = None
        self.audio_output.setVolume(0.8)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.preview)
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(
            lambda ms: print("PLAYER DURATION:", ms / 1000, "seconds")
        )
        # NUEVO: fuente de verdad del estado de reproducción
        self.player.playbackStateChanged.connect(self._on_playback_state)
        # NUEVO: manejar carga asíncrona de setSource
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(
            lambda err, msg: print(f"PLAYER ERROR {err}: {msg}")
        )

        preview_row.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignCenter)
        preview_row.addStretch()
        stage_v.addLayout(preview_row, 1)

        center_v.addWidget(stage, 1)

        tl_container = QFrame()
        tl_container.setObjectName("timelineContainer")
        tl_v = QVBoxLayout(tl_container)
        tl_v.setContentsMargins(0, 0, 0, 0)
        tl_v.setSpacing(0)

        # TIMELINE TOOLBAR
        tool_bar = QFrame()
        tool_bar.setObjectName("timelineToolbar")
        tool_bar.setFixedHeight(42)
        tool_bar.setStyleSheet("""
            QFrame#timelineToolbar {
                background: #171426;
                border-bottom: 1px solid #343052;
            }
        """)

        tool_layout = QHBoxLayout(tool_bar)
        tool_layout.setContentsMargins(12, 4, 12, 4)
        tool_layout.setSpacing(8)

        edit_label = QLabel("EDIT")
        edit_label.setStyleSheet(
            "color: #8f89aa; font-size: 10px; font-weight: 700;"
        )

        split_btn = QPushButton("✂  Split")
        split_btn.setObjectName("purple")
        split_btn.setFixedHeight(30)
        split_btn.setToolTip("Split selected clip at playhead (S)")
        split_btn.clicked.connect(self.split_selected_clip)

        shortcut_hint = QLabel("S")
        shortcut_hint.setStyleSheet("""
            color: #a9a3c2;
            background: #29243e;
            border: 1px solid #403958;
            border-radius: 4px;
            padding: 3px 8px;
        """)

        # NUEVO: botones para crear/borrar pistas de audio
        add_track_btn = QPushButton("＋ Pista")
        add_track_btn.setFixedHeight(30)
        add_track_btn.setToolTip("Añadir una pista de audio vacía")
        add_track_btn.clicked.connect(self.add_audio_track)

        del_track_btn = QPushButton("－ Pista")
        del_track_btn.setFixedHeight(30)
        del_track_btn.setToolTip("Eliminar la última pista de audio si está vacía")
        del_track_btn.clicked.connect(self.remove_audio_track)

        tool_layout.addWidget(edit_label)
        tool_layout.addWidget(split_btn)
        tool_layout.addWidget(shortcut_hint)
        tool_layout.addWidget(add_track_btn)
        tool_layout.addWidget(del_track_btn)
        tool_layout.addStretch()

        tl_v.addWidget(tool_bar)

        transport = QWidget()
        transport.setFixedHeight(44)
        tr_layout = QHBoxLayout(transport)
        tr_layout.setContentsMargins(14, 4, 14, 4)
        tr_layout.setSpacing(12)

        tr_layout.addStretch()

        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setStyleSheet("color: #e6e2f5; font-weight: 600;")

        back5 = QPushButton("5s")
        back5.setFixedSize(34, 34)
        back5.setStyleSheet("QPushButton { background: #221e38; border: 1px solid #322d52; border-radius: 17px; color: #e6e2f5; }")
        back5.clicked.connect(lambda: self.seek_relative(-5.0))

        fwd5 = QPushButton("5s")
        fwd5.setFixedSize(34, 34)
        fwd5.setStyleSheet("QPushButton { background: #221e38; border: 1px solid #322d52; border-radius: 17px; color: #e6e2f5; }")
        fwd5.clicked.connect(lambda: self.seek_relative(5.0))

        play_btn = PlayButton()
        play_btn.clicked.connect(self.toggle_play)
        self.play_btn = play_btn

        # NUEVO: slider de volumen
        vol_label = QLabel("🔊")
        vol_label.setStyleSheet("color: #b9b4d0; font-size: 14px;")
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #2a2540; height: 4px; border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #7c3aed; height: 4px; border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #9b6bff; width: 12px; height: 12px;
                margin: -5px 0; border-radius: 6px;
            }
        """)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)

        tr_layout.addWidget(back5)
        tr_layout.addWidget(fwd5)
        tr_layout.addWidget(play_btn)
        tr_layout.addWidget(self.time_label)
        tr_layout.addWidget(vol_label)
        tr_layout.addWidget(self.volume_slider)
        tr_layout.addStretch()

        tl_v.addWidget(transport)

        self.timeline = TimelineView(
            self.project,
            self.preview,
            self.on_cursor_moved,
            self.preview_clip_at
        )

        self.timeline.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.split_shortcut = QShortcut(
            QKeySequence("S"),
            self.timeline
        )
        self.split_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.split_shortcut.activated.connect(
            self.split_selected_clip
        )

        tl_v.addWidget(self.timeline, 1)

        zoom_bar = QWidget()
        zoom_bar.setFixedHeight(32)
        zb = QHBoxLayout(zoom_bar)
        zb.setContentsMargins(12, 2, 12, 2)
        zb.addStretch()
        for txt in ["-", "+", "Fit"]:
            l = QLabel(txt)
            l.setStyleSheet("color: #9d98b8; padding: 0 6px;")
            zb.addWidget(l)
        tl_v.addWidget(zoom_bar)

        center_v.addWidget(tl_container, 0)
        body_layout.addWidget(center_wrap, 1)

        # RIGHT RAIL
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
        body_layout.addWidget(right_rail)

        # NUEVO: atajos de teclado globales
        self._install_global_shortcuts()

        self.rail_buttons["media"].setChecked(True)
        self.select_rail("media")
        self.refresh_media_grid()

        if self.project.clips:
            self.preview_clip_at(0.0)

    # ─────────────────────────────────────────────
    # NUEVO: pistas de audio
    # ─────────────────────────────────────────────
    def add_audio_track(self):
        self.timeline.add_audio_track()

    def remove_audio_track(self):
        # Avisar si se niega por estar ocupada
        before = self.timeline.lane_count()
        self.timeline.remove_audio_track()
        after = self.timeline.lane_count()
        if before == after:
            QMessageBox.information(
                self, "Pista no eliminada",
                "La última pista está ocupada por un audio o es la única.\n"
                "Mueve o elimina esos audios primero."
            )

    # ─────────────────────────────────────────────
    # NUEVO: helpers
    # ─────────────────────────────────────────────
    def _install_global_shortcuts(self):
        sc_space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        sc_space.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_space.activated.connect(self.toggle_play)

        sc_left = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        sc_left.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_left.activated.connect(lambda: self.seek_relative(-1.0))

        sc_right = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        sc_right.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_right.activated.connect(lambda: self.seek_relative(1.0))

        sc_sleft = QShortcut(QKeySequence("Shift+Left"), self)
        sc_sleft.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_sleft.activated.connect(lambda: self.seek_relative(-5.0))

        sc_sright = QShortcut(QKeySequence("Shift+Right"), self)
        sc_sright.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_sright.activated.connect(lambda: self.seek_relative(5.0))

    def _on_volume_changed(self, value: int):
        self.audio_output.setVolume(value / 100.0)

    def _get_probe(self, path: str) -> Tuple[float, str]:
        """Caché de probe_info para no re-inspeccionar en cada refresh."""
        if path not in self._probe_cache:
            self._probe_cache[path] = probe_info(path)
        return self._probe_cache[path]

    def _on_playback_state(self, state):
        """Mantiene self.is_playing sincronizado con el estado real."""
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        if self.is_playing != playing:
            self.is_playing = playing
            self.play_btn.set_playing(playing)

    def _on_media_status(self, status):
        """Aplica el seek pendiente cuando el media termina de cargarse."""
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._loading_source = False
            if self._pending_seek is not None:
                pos, autoplay = self._pending_seek
                self._pending_seek = None
                self.player.setPosition(pos)
                if autoplay:
                    self.player.play()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self._active_clip is not None:
                self._advance_to_next_clip()

    # ─────────────────────────────────────────────
    # preview / play
    # ─────────────────────────────────────────────
    def preview_clip_at(self, timeline_time: float, autoplay: bool = False):
        for clip in self.project.clips:
            clip_end = clip.timeline_start + clip.duration

            if clip.timeline_start <= timeline_time < clip_end:
                local_time = clip.source_in + timeline_time - clip.timeline_start
                self._active_clip = clip

                current_src = self.player.source().toLocalFile()

                if current_src != clip.source:
                    self._loading_source = True
                    self._pending_seek = (int(local_time * 1000), autoplay)
                    self.player.setSource(QUrl.fromLocalFile(clip.source))
                elif self._loading_source:
                    self._pending_seek = (int(local_time * 1000), autoplay)
                else:
                    self.player.setPosition(int(local_time * 1000))
                    if autoplay:
                        self.player.play()
                return

        self._active_clip = None
        self._pending_seek = None
        self._loading_source = False
        self.player.stop()

    def toggle_play(self):
        if not self.project.clips:
            return

        if self.is_playing:
            self.player.pause()
        else:
            sec = self.timeline.cursor_x / self.timeline.pps
            self.preview_clip_at(sec, autoplay=True)

    def _advance_to_next_clip(self):
        clip = self._active_clip
        if clip is None:
            return

        ordered = sorted(self.project.clips, key=lambda c: c.timeline_start)
        idx = next((i for i, c in enumerate(ordered) if c.id == clip.id), -1)
        next_clip = ordered[idx + 1] if 0 <= idx < len(ordered) - 1 else None

        if next_clip:
            self.timeline.cursor_x = next_clip.timeline_start * self.timeline.pps
            self.timeline.refresh_cursor()
            self.preview_clip_at(next_clip.timeline_start, autoplay=True)
        else:
            end = (clip.timeline_start + clip.duration) * self.timeline.pps
            self.timeline.cursor_x = end
            self.timeline.refresh_cursor()
            self._active_clip = None
            self.player.stop()
            self.update_time_label(end / self.timeline.pps,
                                   self.timeline.total_duration())

    def _on_position_changed(self, position_ms: int):
        if not self._active_clip:
            return

        clip = self._active_clip
        position_sec = position_ms / 1000.0

        # Margen de 20 ms para evitar falsos positivos por redondeo
        if position_sec >= clip.source_out - 0.02:
            self._advance_to_next_clip()
            return

        timeline_sec = clip.timeline_start + position_sec - clip.source_in
        self.timeline.cursor_x = timeline_sec * self.timeline.pps
        self.timeline.refresh_cursor()
        self.update_time_label(timeline_sec, self.timeline.total_duration())

    def seek_relative(self, delta: float):
        total = self.timeline.total_duration()
        sec = self.timeline.cursor_x / self.timeline.pps
        sec = max(0.0, min(total, sec + delta))

        was_playing = self.is_playing

        self.timeline.cursor_x = sec * self.timeline.pps
        self.timeline.refresh_cursor()

        self.preview_clip_at(sec, autoplay=was_playing)
        self.update_time_label(sec, total)

    # ─────────────────────────────────────────────
    # UI callbacks
    # ─────────────────────────────────────────────
    def select_rail(self, key: str):
        for k, b in self.rail_buttons.items():
            b.setChecked(k == key)
        titles = {
            "media": "Mi multimedia",
            "library": "Biblioteca de contenido",
            "templates": "Plantillas",
            "text": "Texto",
            "transitions": "Transiciones",
        }
        self.drawer_title.setText(titles.get(key, ""))
        idx = {
            "media": 0,
            "transitions": 1,
            "library": 2,
            "templates": 3,
            "text": 4
        }
        self.stack.setCurrentIndex(idx.get(key, 0))

    def refresh_media_grid(self):
        while self.media_grid.count():
            item = self.media_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for i, clip in enumerate(self.project.clips):
            dur, _ = self._get_probe(clip.source)
            card = MediaCard(clip.source, dur, self._add_path)
            self.media_grid.addWidget(card, i // 2, i % 2)

    def _add_path(self, path: str):
        if not path or not os.path.exists(path):
            QMessageBox.warning(self, "File not found", path)
            return

        duration, _ = self._get_probe(path)
        start = sum(c.duration for c in self.project.clips)

        clip = Clip(
            id=str(uuid.uuid4()),
            source=path,
            timeline_start=start,
            source_in=0.0,
            source_out=duration,
        )

        self.project.clips.append(clip)

        self.refresh_media_grid()
        self.timeline.refresh()

        self.preview_clip_at(start)
        self.update_time_label(start, self.timeline.total_duration())

    def add_clip(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Importar medios", "",
            "Videos (*.mp4 *.mov *.mkv *.avi)"
        )
        if not paths:
            return
        for p in paths:
            self._add_path(p)

    def add_clip_manual(self):
        path, ok = QInputDialog.getText(self, "Ruta manual", "Pega la ruta completa del video:")
        if ok and path.strip():
            self._add_path(path.strip().strip('"'))

    def on_cursor_moved(self, sec: float, total: float):
        self.update_time_label(sec, total)

    def update_time_label(self, sec: float, total: Optional[float] = None):
        if total is None:
            total = self.timeline.total_duration()
        self.time_label.setText(f"{fmt_time(sec)} / {fmt_time(total)}")

    # ─────────────────────────────────────────────
    # Persistencia
    # ─────────────────────────────────────────────
    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar proyecto", "project.meproj",
            "Project (*.meproj *.json)"
        )

        if path:
            self.project.save(path)
            QMessageBox.information(
                self, "Guardado",
                f"Proyecto guardado en:\n{path}"
            )

    def load_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir proyecto", "",
            "Project (*.meproj *.json)"
        )

        if not path:
            return

        self.player.stop()
        self._active_clip = None
        self._pending_seek = None
        self._loading_source = False

        self.project = Project.load(path)
        self.timeline.project = self.project
        self.timeline.refresh()
        self.refresh_media_grid()

        self.preview_clip_at(0.0)
        self.update_time_label(0.0, self.timeline.total_duration())

    # ─────────────────────────────────────────────
    # Transiciones
    # ─────────────────────────────────────────────
    def apply_transition(self):
        selected = [
            i for i in self.timeline.scene.selectedItems()
            if isinstance(i, ClipItem)
        ]

        if not selected:
            QMessageBox.warning(
                self, "Sin selección",
                "Selecciona un clip en la línea de tiempo primero."
            )
            return

        selected[0].clip.transition_after = {
            "type": self.trans_combo.currentText(),
            "duration": self.trans_dur.value()
        }

        self.timeline.refresh()

    # Split
    
    def split_selected_clip(self):
        selected = [
            item for item in self.timeline.scene.selectedItems()
            if isinstance(item, ClipItem)
        ]

        if len(selected) != 1:
            QMessageBox.warning(
                self,
                "Selección",
                "Selecciona solamente un clip para dividirlo."
            )
            return

        clip_item = selected[0]
        clip = clip_item.clip

        split_time = self.timeline.cursor_x / self.timeline.pps
        clip_start = clip.timeline_start
        original_source_out = clip.source_out
        original_duration = clip.duration
        clip_end = clip_start + original_duration

        epsilon = 0.001

        if not (clip_start + epsilon < split_time < clip_end - epsilon):
            QMessageBox.warning(
                self,
                "Posición inválida",
                "Coloca el cabezal dentro del clip para dividirlo."
            )
            return

        pps = self.timeline.pps
        left_duration = split_time - clip_start
        source_split = clip.source_in + left_duration

        # Referencia directa al audio (evita búsqueda por posición)
        audio_item = getattr(clip_item, "audio_item", None)

        original_transition = clip.transition_after

        clip.source_out = source_split
        clip.transition_after = None
        clip_item.setRect(0, 0, max(36.0, left_duration * pps), CLIP_H)
        clip_item.audio_item = audio_item

        right_clip = Clip(
            id=str(uuid.uuid4()),
            source=clip.source,
            timeline_start=split_time,
            source_in=source_split,
            source_out=original_source_out,
            transition_after=original_transition
        )

        clip_index = self.project.clips.index(clip)
        self.project.clips.insert(clip_index + 1, right_clip)

        right_item = ClipItem(right_clip, self.timeline, pps)
        self.timeline.scene.addItem(right_item)

        if audio_item is not None:
            audio_item.setRect(0, 0, max(30.0, left_duration * pps), AUDIO_H)

        right_audio = AudioBlockItem(
            right_clip.timeline_start,
            right_clip.duration,
            pps,
            os.path.basename(right_clip.source)[:8],
            right_clip.id
        )
        self.timeline.scene.addItem(right_audio)
        right_item.audio_item = right_audio

        clip_item.setSelected(False)
        right_item.setSelected(True)

        self.timeline.refresh_cursor()
        self.on_cursor_moved(split_time, self.timeline.total_duration())

    # ─────────────────────────────────────────────
    # Export
    # ─────────────────────────────────────────────
    def export_video(self):
        if not self.project.clips:
            QMessageBox.warning(
                self, "Sin clips",
                "Agrega al menos un clip primero."
            )
            return

        if not shutil.which("ffmpeg"):
            QMessageBox.critical(
                self, "FFmpeg faltante",
                "Instala FFmpeg: winget install Gyan.FFmpeg"
            )
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar MP4", "output.mp4", "MP4 (*.mp4)"
        )

        if not path:
            return

        try:
            export_project(self.project, path)
            QMessageBox.information(
                self, "Listo", f"Exportado a:\n{path}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Error al exportar", str(e))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
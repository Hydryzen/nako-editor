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
from functools import lru_cache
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
    QScrollArea, QGridLayout, QMenu, QSlider
)


# ─────────────────────────────────────────────
# Module-level constants
# ─────────────────────────────────────────────
STYLESHEET = """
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
QPushButton#round {
    background: #221e38;
    border: 1px solid #322d52;
    border-radius: 17px;
    color: #e6e2f5;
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
QFrame#timelineToolbar {
    background: #171426;
    border-bottom: 1px solid #343052;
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
"""

RAIL_CONFIG = {
    "media": ("Mi multimedia", 0),
    "library": ("Biblioteca de contenido", 2),
    "templates": ("Plantillas", 3),
    "text": ("Texto", 4),
    "transitions": ("Transiciones", 1),
}


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────
def make_button(text, *, name=None, fixed_size=None, min_height=None,
                tooltip=None, callback=None, checkable=False):
    btn = QPushButton(text)
    if name:
        btn.setObjectName(name)
    if fixed_size:
        btn.setFixedSize(*fixed_size)
    if min_height:
        btn.setMinimumHeight(min_height)
    if tooltip:
        btn.setToolTip(tooltip)
    if checkable:
        btn.setCheckable(True)
    if callback:
        btn.clicked.connect(callback)
    return btn


def centered(row, widget, stretch=1):
    row.addStretch(stretch)
    row.addWidget(widget)
    row.addStretch(stretch)


def _folder_path(cx, cy):
    p = QPainterPath()
    p.moveTo(cx - 11, cy - 6)
    p.lineTo(cx - 4, cy - 6)
    p.lineTo(cx - 1, cy - 3)
    p.lineTo(cx + 11, cy - 3)
    p.lineTo(cx + 11, cy + 8)
    p.lineTo(cx - 11, cy + 8)
    p.closeSubpath()
    return p


def _draw_library(p, cx, cy):
    p.drawRoundedRect(QRectF(cx - 11, cy - 7, 9, 14), 1.5, 1.5)
    p.drawRoundedRect(QRectF(cx - 1, cy - 7, 9, 14), 1.5, 1.5)
    p.drawLine(QPointF(cx - 9, cy + 3), QPointF(cx - 4, cy + 3))
    p.drawLine(QPointF(cx + 1, cy + 3), QPointF(cx + 6, cy + 3))


def _draw_templates(p, cx, cy):
    for x in (cx - 11, cx + 1):
        for y in (cy - 7, cy + 1):
            p.drawRoundedRect(QRectF(x, y, 10, 7), 1.5, 1.5)


def _draw_text(p, cx, cy):
    p.drawLine(QPointF(cx - 10, cy - 5), QPointF(cx + 10, cy - 5))
    p.drawLine(QPointF(cx, cy - 5), QPointF(cx, cy + 8))


def _draw_transitions(p, cx, cy):
    p.drawPolygon(QPolygonF([
        QPointF(cx - 11, cy - 6), QPointF(cx - 11, cy + 7), QPointF(cx - 1, cy + 0.5)
    ]))
    p.drawPolygon(QPolygonF([
        QPointF(cx + 11, cy - 6), QPointF(cx + 11, cy + 7), QPointF(cx + 1, cy + 0.5)
    ]))


ICON_DRAWERS = {
    "media": lambda p, cx, cy: p.drawPath(_folder_path(cx, cy)),
    "library": _draw_library,
    "templates": _draw_templates,
    "text": _draw_text,
    "transitions": _draw_transitions,
}


def draw_icon(painter: QPainter, kind: str, cx: float, cy: float, col: QColor):
    pen = QPen(col, 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    ICON_DRAWERS.get(kind, lambda *a: None)(painter, cx, cy)


@lru_cache(maxsize=256)
def _probe_cached(path: str) -> Tuple[float, str]:
    return probe_info(path)


# ─────────────────────────────────────────────
# Widgets
# ─────────────────────────────────────────────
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
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            self.text()
        )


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
            p.drawPolygon(QPolygonF([
                QPointF(13, 10), QPointF(13, 24), QPointF(24, 17)
            ]))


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
        self.thumb_label.setStyleSheet(
            "border-radius: 4px; background: #0b0914; border: none;"
        )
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
        self.dur_label.setStyleSheet(
            "color: #9b6bff; font-size: 10px; font-weight: 600; border: none;"
        )

        v.addWidget(self.thumb_label)
        v.addWidget(self.name_label)
        v.addWidget(self.dur_label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_add(self.path)


# ─────────────────────────────────────────────
# MainWindow
# ─────────────────────────────────────────────
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Project 4")
        self.resize(1450, 900)
        self.setStyleSheet(STYLESHEET)

        self.project = Project()
        self._pending_seek: Optional[Tuple[int, bool]] = None
        self._loading_source = False

        self._build_ui()
        self._install_global_shortcuts()

        self.rail_buttons["media"].setChecked(True)
        self.select_rail("media")
        self.refresh_media_grid()
        self.preview_clip_at(0.0)

    # ─────────────────────────────────────────────
    # UI construction
    # ─────────────────────────────────────────────
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_top_bar())

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root.addWidget(body, 1)

        body_layout.addWidget(self._build_rail())
        body_layout.addWidget(self._build_drawer())
        body_layout.addWidget(self._build_center(), 1)
        body_layout.addWidget(self._build_right_rail())

    def _build_top_bar(self):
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
        proj_title.setStyleSheet(
            "background: #1e1a33; border: 1px solid #2e2950; "
            "padding: 4px 10px; border-radius: 5px;"
        )
        top_layout.addWidget(proj_title)

        top_layout.addStretch()
        top_layout.addWidget(make_button("Guardar", callback=self.save_project))
        top_layout.addWidget(make_button("Abrir", callback=self.load_project))

        avatar = QLabel("FI")
        avatar.setFixedSize(28, 28)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet(
            "background: #2e2950; border: 1px solid #3b3566; "
            "border-radius: 14px; font-weight: bold; color: white;"
        )
        top_layout.addWidget(avatar)
        return top_bar

    def _build_rail(self):
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(78)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(2, 8, 2, 8)
        rail_layout.setSpacing(4)

        self.rail_buttons = {}
        for key, label, kind in [
            ("media", "Mi multimedia", "media"),
            ("library", "Biblioteca", "library"),
            ("templates", "Plantillas", "templates"),
            ("text", "Texto", "text"),
            ("transitions", "Transiciones", "transitions"),
        ]:
            rb = RailButton(kind, label)
            rb.clicked.connect(lambda checked, k=key: self.select_rail(k))
            rail_layout.addWidget(rb)
            self.rail_buttons[key] = rb

        rail_layout.addStretch()
        return rail

    def _build_drawer(self):
        drawer = QFrame()
        drawer.setObjectName("drawer")
        drawer.setFixedWidth(250)
        drawer_layout = QVBoxLayout(drawer)
        drawer_layout.setContentsMargins(12, 12, 12, 12)
        drawer_layout.setSpacing(8)

        header_row = QHBoxLayout()
        self.drawer_title = QLabel("Mi multimedia")
        self.drawer_title.setStyleSheet(
            "font-size: 14px; font-weight: 600; color: white;"
        )
        header_row.addWidget(self.drawer_title)
        header_row.addStretch()
        drawer_layout.addLayout(header_row)

        self.stack = QStackedWidget()
        drawer_layout.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_media_panel())
        self.stack.addWidget(self._build_transitions_panel())

        for _ in range(3):
            w = QWidget()
            l = QVBoxLayout(w)
            lbl = QLabel("Sección en desarrollo")
            lbl.setStyleSheet("color: #8f89ad;")
            l.addWidget(lbl)
            l.addStretch()
            self.stack.addWidget(w)

        return drawer

    def _build_media_panel(self):
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        import_row = QHBoxLayout()
        import_row.addWidget(
            make_button("Importar medios", name="purple",
                        min_height=34, callback=self.add_clip), 1
        )
        import_row.addWidget(
            make_button("▾", name="purple", fixed_size=(28, 34),
                        callback=self.add_clip_manual)
        )
        v.addLayout(import_row)

        tools_row = QHBoxLayout()
        chk = QCheckBox()
        chk.setStyleSheet(
            "QCheckBox::indicator { width: 14px; height: 14px; "
            "border: 1px solid #4b4570; border-radius: 3px; background: #1a1730; }"
        )
        tools_row.addWidget(chk)
        tools_row.addStretch()
        v.addLayout(tools_row)

        self.media_scroll = QScrollArea()
        self.media_scroll.setWidgetResizable(True)
        self.media_grid_container = QWidget()
        self.media_grid = QGridLayout(self.media_grid_container)
        self.media_grid.setContentsMargins(0, 0, 0, 0)
        self.media_grid.setSpacing(8)
        self.media_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.media_scroll.setWidget(self.media_grid_container)
        v.addWidget(self.media_scroll, 1)
        return panel

    def _build_transitions_panel(self):
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(QLabel("Tipo de transición:"))
        self.trans_combo = QComboBox()
        self.trans_combo.addItems(["fade"])
        v.addWidget(self.trans_combo)
        v.addWidget(QLabel("Duración (s):"))
        self.trans_dur = QDoubleSpinBox()
        self.trans_dur.setRange(0.1, 5.0)
        self.trans_dur.setValue(0.5)
        v.addWidget(self.trans_dur)
        v.addWidget(make_button("Aplicar al clip seleccionado", name="purple",
                                callback=self.apply_transition))
        v.addStretch()
        return panel

    def _build_center(self):
        center_wrap = QWidget()
        center_v = QVBoxLayout(center_wrap)
        center_v.setContentsMargins(10, 10, 10, 10)
        center_v.setSpacing(10)

        center_v.addWidget(self._build_stage(), 1)
        center_v.addWidget(self._build_timeline_container(), 0)
        return center_wrap

    def _build_stage(self):
        stage = QFrame()
        stage.setObjectName("stage")
        stage_v = QVBoxLayout(stage)
        stage_v.setContentsMargins(12, 10, 12, 10)
        stage_v.setSpacing(8)

        stage_top = QHBoxLayout()
        for sym in ("↶", "↷"):
            lbl = QLabel(sym)
            lbl.setStyleSheet("font-size:16px; color:#6d688a;")
            stage_top.addWidget(lbl)
        stage_top.addStretch()

        stage_top.addWidget(make_button(
            "Tamaño  ▾",
            callback=None
        ))
        stage_top.addStretch()

        share_btn = make_button("Compartir  ▾")
        share_btn.setStyleSheet(
            "background: #221e38; border: 1px solid #322d52; "
            "padding: 5px 10px; border-radius: 6px;"
        )
        stage_top.addWidget(share_btn)
        stage_top.addWidget(make_button("Exportar", name="exportBtn",
                                        callback=self.export_video))
        stage_v.addLayout(stage_top)

        preview_row = QHBoxLayout()
        self.preview = QVideoWidget()
        self.preview.setMinimumSize(320, 180)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.preview.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.preview.setStyleSheet(
            "background-color: #000000; border: 1px solid #262140; border-radius: 8px;"
        )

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
        self.player.playbackStateChanged.connect(self._on_playback_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(
            lambda err, msg: print(f"PLAYER ERROR {err}: {msg}")
        )

        centered(preview_row, self.preview, 1)
        preview_row.insertWidget(0, self.preview, 0, Qt.AlignmentFlag.AlignCenter)
        # Simplest: just add the preview centered manually
        preview_row.removeWidget(self.preview)
        preview_row.addStretch()
        preview_row.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignCenter)
        preview_row.addStretch()

        stage_v.addLayout(preview_row, 1)
        return stage

    def _build_timeline_container(self):
        container = QFrame()
        container.setObjectName("timelineContainer")
        v = QVBoxLayout(container)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        v.addWidget(self._build_timeline_toolbar())
        v.addWidget(self._build_transport())

        self.timeline = TimelineView(
            self.project, self.preview,
            self.on_cursor_moved, self.preview_clip_at
        )
        self.timeline.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.split_shortcut = QShortcut(QKeySequence("S"), self.timeline)
        self.split_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.split_shortcut.activated.connect(self.split_selected_clip)

        v.addWidget(self.timeline, 1)

        zoom_bar = QWidget()
        zoom_bar.setFixedHeight(32)
        zb = QHBoxLayout(zoom_bar)
        zb.setContentsMargins(12, 2, 12, 2)
        zb.addStretch()
        for txt in ("-", "+", "Fit"):
            l = QLabel(txt)
            l.setStyleSheet("color: #9d98b8; padding: 0 6px;")
            zb.addWidget(l)
        v.addWidget(zoom_bar)
        return container

    def _build_timeline_toolbar(self):
        bar = QFrame()
        bar.setObjectName("timelineToolbar")
        bar.setFixedHeight(42)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(8)

        edit_label = QLabel("EDIT")
        edit_label.setStyleSheet(
            "color: #8f89aa; font-size: 10px; font-weight: 700;"
        )
        layout.addWidget(edit_label)

        layout.addWidget(make_button(
            "✂  Split", name="purple", fixed_size=(None, 30),
            tooltip="Split selected clip at playhead (S)",
            callback=self.split_selected_clip
        ))

        shortcut_hint = QLabel("S")
        shortcut_hint.setStyleSheet(
            "color: #a9a3c2; background: #29243e; border: 1px solid #403958; "
            "border-radius: 4px; padding: 3px 8px;"
        )
        layout.addWidget(shortcut_hint)

        layout.addWidget(make_button(
            "＋ Pista", min_height=30,
            tooltip="Añadir una pista de audio vacía",
            callback=self.add_audio_track
        ))
        layout.addWidget(make_button(
            "－ Pista", min_height=30,
            tooltip="Eliminar la última pista de audio si está vacía",
            callback=self.remove_audio_track
        ))
        layout.addStretch()
        return bar

    def _build_transport(self):
        transport = QWidget()
        transport.setFixedHeight(44)
        layout = QHBoxLayout(transport)
        layout.setContentsMargins(14, 4, 14, 4)
        layout.setSpacing(12)

        layout.addStretch()

        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setStyleSheet("color: #e6e2f5; font-weight: 600;")

        layout.addWidget(make_button(
            "5s", name="round", fixed_size=(34, 34),
            callback=lambda: self.seek_relative(-5.0)
        ))
        layout.addWidget(make_button(
            "5s", name="round", fixed_size=(34, 34),
            callback=lambda: self.seek_relative(5.0)
        ))

        self.play_btn = PlayButton()
        self.play_btn.clicked.connect(self.toggle_play)
        layout.addWidget(self.play_btn)

        layout.addWidget(self.time_label)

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

        layout.addWidget(vol_label)
        layout.addWidget(self.volume_slider)
        layout.addStretch()
        return transport

    def _build_right_rail(self):
        rail = QFrame()
        rail.setObjectName("rightRail")
        rail.setFixedWidth(64)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(4, 12, 4, 12)
        sub_lbl = QLabel("CC\nSubtítulos")
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setStyleSheet("color: #b9b4d0; font-size: 11px;")
        layout.addWidget(sub_lbl)
        layout.addStretch()
        return rail

    # ─────────────────────────────────────────────
    # Derived state
    # ─────────────────────────────────────────────
    @property
    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    # ─────────────────────────────────────────────
    # Audio tracks
    # ─────────────────────────────────────────────
    def add_audio_track(self):
        self.timeline.add_audio_track()

    def remove_audio_track(self):
        before = self.timeline.lane_count()
        self.timeline.remove_audio_track()
        if before == self.timeline.lane_count():
            QMessageBox.information(
                self, "Pista no eliminada",
                "La última pista está ocupada por un audio o es la única.\n"
                "Mueve o elimina esos audios primero."
            )

    # ─────────────────────────────────────────────
    # Shortcuts
    # ─────────────────────────────────────────────
    def _install_global_shortcuts(self):
        shortcuts = [
            (Qt.Key.Key_Space, self.toggle_play),
            (Qt.Key.Key_Left, lambda: self.seek_relative(-1.0)),
            (Qt.Key.Key_Right, lambda: self.seek_relative(1.0)),
            ("Shift+Left", lambda: self.seek_relative(-5.0)),
            ("Shift+Right", lambda: self.seek_relative(5.0)),
        ]
        for key, fn in shortcuts:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
            sc.activated.connect(fn)

    def _on_volume_changed(self, value: int):
        self.audio_output.setVolume(value / 100.0)

    # ─────────────────────────────────────────────
    # Playback state
    # ─────────────────────────────────────────────
    def _on_playback_state(self, state):
        self.play_btn.set_playing(
            state == QMediaPlayer.PlaybackState.PlayingState
        )

    def _on_media_status(self, status):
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

    def _load_source(self, source: str, position_ms: int, autoplay: bool):
        if self.player.source().toLocalFile() != source:
            self._loading_source = True
            self._pending_seek = (position_ms, autoplay)
            self.player.setSource(QUrl.fromLocalFile(source))
        elif self._loading_source:
            self._pending_seek = (position_ms, autoplay)
        else:
            self.player.setPosition(position_ms)
            if autoplay:
                self.player.play()

    def preview_clip_at(self, timeline_time: float, autoplay: bool = False):
        for clip in self.project.clips:
            clip_end = clip.timeline_start + clip.duration
            if clip.timeline_start <= timeline_time < clip_end:
                local_time = clip.source_in + timeline_time - clip.timeline_start
                self._active_clip = clip
                self._load_source(clip.source, int(local_time * 1000), autoplay)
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
            self.update_time_label(
                end / self.timeline.pps, self.timeline.total_duration()
            )

    def _on_position_changed(self, position_ms: int):
        if not self._active_clip:
            return

        clip = self._active_clip
        position_sec = position_ms / 1000.0

        if position_sec >= clip.source_out - 0.02:
            self._advance_to_next_clip()
            return

        timeline_sec = clip.timeline_start + position_sec - clip.source_in
        self.timeline.cursor_x = timeline_sec * self.timeline.pps
        self.timeline.refresh_cursor()
        self.update_time_label(timeline_sec, self.timeline.total_duration())

    def seek_relative(self, delta: float):
        total = self.timeline.total
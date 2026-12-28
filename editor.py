from ui.ui import EditorUI, MediaCard
from project.models import Clip, AudioClip, Project
from timeline.items import ClipItem, AudioBlockItem
from transitions.transitions import TransitionItem
from timeline.timeline import TimelineView, fmt_time, PPS_DEFAULT, RULER_H, TRACK_Y, CLIP_H, AUDIO_Y, AUDIO_H
from media.media import probe_info, get_thumb, get_thumb_async, PreviewWidget, _thumb_cache, _thumb_pending
from export.exporter import export_project
from playback.controller import PlaybackController
import sys
import json
import uuid
import subprocess
import shutil
import os
from dataclasses import dataclass, asdict, field
from typing import List, Optional, Tuple
import cv2
from PySide6.QtCore import Qt, QRectF, QPointF, QTimer, QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtGui import QImage, QPixmap, QPen, QBrush, QColor, QPainter, QFont, QPainterPath, QPolygonF, QShortcut, QKeySequence
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFileDialog, QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsLineItem, QMessageBox, QComboBox, QDoubleSpinBox, QInputDialog, QFrame, QSizePolicy, QStackedWidget, QToolButton, QCheckBox, QScrollArea, QGridLayout, QMenu, QSlider, QDialog, QDialogButtonBox
import ctypes
from debugger import info, exception
from project.history import recorded

class Frame(ctypes.Structure):
    _fields_ = [
        ("pixels", ctypes.POINTER(ctypes.c_ubyte)),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("stride", ctypes.c_int),
    ]


class ExportResolutionDialog(QDialog):

    OPTIONS = [
        ("Original", None),
        ("360p (640 x 360)", (640, 360)),
        ("480p (854 x 480)", (854, 480)),
        ("720p (1280 x 720)", (1280, 720)),
        ("1080p (1920 x 1080)", (1920, 1080)),
        ("1440p (2560 x 1440)", (2560, 1440)),
        ("4K (3840 x 2160)", (3840, 2160)),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Resolucion de exportacion")
        self.setModal(True)
        self.setMinimumWidth(360)

        self.setStyleSheet("""
            QDialog {
                background: #141224;
            }
            QLabel {
                color: #e6e2f5;
            }
            QComboBox {
                background: #201c36;
                border: 1px solid #322d52;
                border-radius: 5px;
                padding: 6px;
                color: #e6e2f5;
            }
            QPushButton {
                background: #221e38;
                border: 1px solid #343052;
                border-radius: 6px;
                padding: 6px 12px;
                color: #e6e2f5;
            }
            QPushButton:hover {
                background: #2d2850;
            }
        """)

        layout = QVBoxLayout(self)

        label = QLabel("Selecciona la resolucion de salida:")
        layout.addWidget(label)

        self.combo = QComboBox(self)

        for name, resolution in self.OPTIONS:
            self.combo.addItem(name, resolution)

        layout.addWidget(self.combo)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout.addWidget(buttons)

    def selected_resolution(self):
        return self.combo.currentData()


class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.engine = engine
        self.setWindowTitle('Nako Editor')
        self.resize(1450, 900)
        self.setStyleSheet("\n            QMainWindow { background: #0f0d1a; }\n            QWidget { color: #e6e2f5; font-family: 'Segoe UI'; font-size: 12px; }\n            QPushButton {\n                background: #221e38;\n                border: 1px solid #343052;\n                border-radius: 6px;\n                padding: 6px 12px;\n                color: #e6e2f5;\n            }\n            QPushButton:hover { background: #2d2850; }\n            QPushButton#purple {\n                background: #7c3aed;\n                border: 1px solid #8b5cf6;\n                font-weight: 600;\n            }\n            QPushButton#purple:hover { background: #8b5cf6; }\n            QPushButton#exportBtn {\n                background: #7c3aed;\n                border: 1px solid #9b6bff;\n                border-radius: 6px;\n                padding: 6px 16px;\n                font-weight: 600;\n            }\n            QFrame#topBar {\n                background: #141224;\n                border-bottom: 1px solid #23203a;\n            }\n            QFrame#rail {\n                background: #121020;\n                border-right: 1px solid #221e38;\n            }\n            QFrame#drawer {\n                background: #19162b;\n                border-right: 1px solid #262140;\n            }\n            QFrame#stage {\n                background: #121020;\n                border: 1px solid #221e38;\n            }\n            QFrame#timelineContainer {\n                background: #171526;\n                border-top: 1px solid #262140;\n            }\n            QFrame#rightRail {\n                background: #121020;\n                border-left: 1px solid #221e38;\n            }\n            QComboBox, QDoubleSpinBox {\n                background: #201c36;\n                border: 1px solid #322d52;\n                border-radius: 5px;\n                padding: 3px;\n            }\n            QScrollArea { border: none; background: transparent; }\n        ")
        self.project = Project()
        self.media_files = []
        self._probe_cache: dict[str, Tuple[float, str]] = {}
        self.ui = EditorUI(self)
        self.timeline = TimelineView(self.project, self.ui.preview, self.on_cursor_moved, self.preview_clip_at)
        self.playback = PlaybackController(parent=self, preview=self.ui.preview, get_project=lambda: self.project, get_timeline=lambda: self.timeline, on_time_changed=self.update_time_label, on_playing_changed=self.ui.play_btn.set_playing)
        self.timeline.on_history_applied = self._on_history_applied
        self.timeline.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.split_shortcut = QShortcut(QKeySequence('S'), self.timeline)
        self.split_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.split_shortcut.activated.connect(self.split_selected_clip)
        self.ui.timeline_layout.addWidget(self.timeline, 1)
        self.ui.finish_timeline()
        self._install_global_shortcuts()
        from ui.text_tool import install_text_tool
        install_text_tool(self)
        self.refresh_media_grid()
        if self.project.clips:
            self.preview_clip_at(0.0)

    @property
    def history(self):
        return self.timeline.history

    def _on_history_applied(self):
        sec = self.timeline.cursor_x / self.timeline.pps
        self.preview_clip_at(sec, autoplay=self.playback.is_playing)
        self.update_time_label(sec, self.timeline.total_duration())

    def add_audio_track(self):
        self.timeline.add_audio_track()

    def remove_audio_track(self):
        before = self.timeline.lane_count()
        self.timeline.remove_audio_track()
        after = self.timeline.lane_count()
        if before == after:
            QMessageBox.information(self, 'Pista no eliminada', 'La última pista está ocupada por un audio o es la única.\nMueve o elimina esos audios primero.')

    def _install_global_shortcuts(self):
        for keys, slot in (
            ('Ctrl+Z', lambda: self.history.undo()),
            ('Ctrl+Shift+Z', lambda: self.history.redo()),
            ('Ctrl+Y', lambda: self.history.redo()),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(slot)
        sc_space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        sc_space.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_space.activated.connect(self.toggle_play)
        sc_left = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        sc_left.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_left.activated.connect(lambda: self.seek_relative(-1.0))
        sc_right = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        sc_right.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_right.activated.connect(lambda: self.seek_relative(1.0))
        sc_sleft = QShortcut(QKeySequence('Shift+Left'), self)
        sc_sleft.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_sleft.activated.connect(lambda: self.seek_relative(-5.0))
        sc_sright = QShortcut(QKeySequence('Shift+Right'), self)
        sc_sright.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_sright.activated.connect(lambda: self.seek_relative(5.0))

    def _on_volume_changed(self, value):
        self.playback.set_volume(value)

    def _get_probe(self, path: str) -> Tuple[float, str]:
        if path not in self._probe_cache:
            self._probe_cache[path] = probe_info(path)
        return self._probe_cache[path]

    def preview_clip_at(self, timeline_time, autoplay=False):
        self.playback.preview_clip_at(timeline_time, autoplay)

    def toggle_play(self):
        self.playback.toggle_play()

    def seek_relative(self, delta):
        self.playback.seek_relative(delta)

    def seek_to_progress(self):
        total = self.timeline.total_duration()

        if total <= 0:
            return

        value = self.ui.progress_slider.value()
        sec = (value / 10000.0) * total

        was_playing = self.playback.is_playing

        self.timeline.cursor_x = sec * self.timeline.pps
        self.timeline.refresh_cursor()

        self.preview_clip_at(sec, autoplay=was_playing)
        self.update_time_label(sec, total)

    def refresh_media_grid(self):
        self.ui.selected_media = None
        while self.ui.media_grid.count():
            item = self.ui.media_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for i, path in enumerate(self.media_files):
            try:
                dur, _ = self._get_probe(path)
            except Exception as exc:
                print(f"No se pudo leer {path}: {exc}")
                continue

            card = MediaCard(path, dur, self._add_path, self.ui.select_media)
            self.ui.media_grid.addWidget(card, i // 2, i % 2)


    def _add_path(self, path: str):
        """Importa un archivo a la biblioteca; no modifica el timeline."""
        if not path or not os.path.isfile(path):
            QMessageBox.warning(self, 'Archivo no encontrado', str(path))
            return

        path = os.path.abspath(path)

        if path in self.media_files:
            return

        try:
            self._get_probe(path)
        except Exception as exc:
            QMessageBox.warning(self, 'Medio no v?lido', str(exc))
            return

        self.media_files.append(path)
        self.refresh_media_grid()

    @recorded("Añadir clip")
    def add_to_timeline(self, path: str):
        """Crea un clip nuevo en el timeline a partir de un medio importado."""
        if not path or not os.path.isfile(path):
            QMessageBox.warning(self, 'Archivo no encontrado', str(path))
            return

        try:
            duration, _ = self._get_probe(path)
        except Exception as exc:
            QMessageBox.warning(self, 'Medio no v?lido', str(exc))
            return

        start = self.timeline.total_duration()
        clip = Clip(
            id=str(uuid.uuid4()),
            source=path,
            timeline_start=start,
            source_in=0.0,
            source_out=duration
        )
        if not self.timeline.editing.insert_clip(clip, track_index=0, allow_shift=True):
            return
        start = clip.timeline_start
        self.timeline.refresh()
        self.preview_clip_at(start)
        self.update_time_label(start, self.timeline.total_duration())

    def add_clip(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            'Importar medios',
            '',
            'Medios (*.mp4 *.mov *.mkv *.avi *.jpg *.jpeg *.png)'
        )

        for path in paths:
            self._add_path(path)

    def add_clip_manual(self):
        path, ok = QInputDialog.getText(
            self, 'Ruta manual',
            'Pega la ruta completa del video o imagen:'
        )
        if ok and path.strip():
            self._add_path(path.strip().strip('"'))

    def on_cursor_moved(self, sec: float, total: float):
        self.update_time_label(sec, total)

    def update_time_label(self, sec: float, total: Optional[float] = None):
        if total is None:
            total = self.timeline.total_duration()

        self.ui.time_label.setText(
            f'{fmt_time(sec)} / {fmt_time(total)}'
        )

        if total <= 0:
            self.ui.progress_slider.setValue(0)

        elif not self.ui.progress_slider.isSliderDown():
            value = int((sec / total) * 10000)
            self.ui.progress_slider.setValue(
                max(0, min(10000, value))
            )

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Guardar proyecto', 'project.meproj', 'Project (*.meproj *.json)')
        if path:
            self.project.save(path)
            QMessageBox.information(self, 'Guardado', f'Proyecto guardado en:\n{path}')

    def load_project(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Abrir proyecto', '', 'Project (*.meproj *.json)')
        if not path:
            return
        self.playback.stop()
        self.project = Project.load(path)
        for clip in self.project.clips:
            source = os.path.abspath(clip.source)
            if os.path.isfile(source) and source not in self.media_files:
                self.media_files.append(source)
        self.timeline.set_project(self.project)
        self.refresh_media_grid()
        self.preview_clip_at(0.0)
        self.update_time_label(0.0, self.timeline.total_duration())

    @recorded("Aplicar transición")
    def apply_transition(self):
        selected = [i for i in self.timeline.scene.selectedItems() if isinstance(i, (ClipItem, AudioBlockItem))]
        if not selected:
            QMessageBox.warning(self, 'Sin selección', 'Selecciona un clip en la línea de tiempo primero.')
            return
        panel = getattr(self.ui, 'transitions_panel', None)
        dur = float(panel.duration_spin.value()) if panel is not None else float(self.ui.trans_dur.value())
        item = selected[0]
        if isinstance(item, AudioBlockItem) and item.audio_clip is not None:
            ac = item.audio_clip
            lane = 0 if ac.track is None else max(0, int(ac.track))
            cut = float(ac.timeline_start) + float(ac.duration)
            pair = self.timeline.editing.find_cut_pair('audio', lane, cut, max_distance=0.1)
            if pair is None:
                QMessageBox.warning(self, 'Sin corte adyacente', 'El clip de audio debe ser consecutivo a otro en la misma pista.')
                return
            left, right, _ = pair
            added = self.timeline.editing.add_transition('audio', left.id, right.id, trans_type='crossfade', duration=dur)
        else:
            clip = item.clip
            track = self.timeline.clip_track(clip)
            cut = float(clip.timeline_start) + float(clip.duration)
            pair = self.timeline.editing.find_cut_pair('video', track, cut, max_distance=0.1)
            if pair is None:
                QMessageBox.warning(self, 'Sin corte adyacente', 'El clip debe ser consecutivo a otro en la misma pista.')
                return
            left, right, _ = pair
            trans_type = panel.selected_video_type() if panel is not None else 'cross_dissolve'
            added = self.timeline.editing.add_transition('video', left.id, right.id, trans_type=trans_type, duration=dur)
        if added is None:
            QMessageBox.warning(self, 'Sin espacio', 'No hay margen para otra transición en este corte.')
            return
        self.timeline.refresh()
        self.timeline._preview_at_cursor()

    @recorded("Dividir")
    def split_selected_clip(self):
        split_time = (
            self.timeline.cursor_x / self.timeline.pps
            if self.timeline.pps > 0 else 0.0
        )
        selected = [
            item for item in self.timeline.scene.selectedItems()
            if isinstance(item, (ClipItem, AudioBlockItem))
        ]

        if not selected:
            if self.timeline.split_at_cursor():
                self.timeline.refresh_cursor()
                self.on_cursor_moved(
                    split_time,
                    self.timeline.total_duration()
                )
                return
            QMessageBox.warning(
                self,
                'Posici?n inv?lida',
                'Selecciona un clip o coloca el cabezal dentro de un clip para dividirlo.'
            )
            return

        if len(selected) == 1 and isinstance(selected[0], ClipItem):
            clip = selected[0].clip
            right_clip = self.timeline.editing.split_clip(clip, split_time)

            if right_clip is None:
                QMessageBox.warning(
                    self,
                    'Posici?n inv?lida',
                    'Coloca el cabezal dentro del clip para dividirlo.'
                )
                return

            self.timeline.refresh()

            clip_item = self.timeline._items_by_clip_id.get(clip.id)
            right_item = self.timeline._items_by_clip_id.get(right_clip.id)

            if clip_item is not None:
                clip_item.setSelected(False)

            if right_item is not None:
                right_item.setSelected(True)

            self.timeline.refresh_cursor()
            self.on_cursor_moved(
                split_time,
                self.timeline.total_duration()
            )
            return

        if len(selected) == 1 and isinstance(selected[0], AudioBlockItem):
            audio_item = selected[0]
            if audio_item.audio_clip_id:
                audio = next(
                    (a for a in self.project.audio_clips if a.id == audio_item.audio_clip_id),
                    None,
                )
                right_audio = (
                    self.timeline.editing.split_audio(audio, split_time)
                    if audio is not None else None
                )
                if right_audio is None:
                    QMessageBox.warning(
                        self,
                        'Posici?n inv?lida',
                        'Coloca el cabezal dentro del clip para dividirlo.'
                    )
                    return

                self.timeline.refresh()

                left_item = self.timeline._items_by_audio_id.get(audio.id)
                right_item = self.timeline._items_by_audio_id.get(right_audio.id)

                if left_item is not None:
                    left_item.setSelected(False)

                if right_item is not None:
                    right_item.setSelected(True)

                self.timeline.refresh_cursor()
                self.on_cursor_moved(
                    split_time,
                    self.timeline.total_duration()
                )
                self.timeline._preview_at_cursor()
                return

            if audio_item.clip_id:
                clip = next(
                    (c for c in self.project.clips if c.id == audio_item.clip_id),
                    None,
                )
                right_clip = (
                    self.timeline.editing.split_clip(clip, split_time)
                    if clip is not None else None
                )
                if right_clip is None:
                    QMessageBox.warning(
                        self,
                        'Posici?n inv?lida',
                        'Coloca el cabezal dentro del clip para dividirlo.'
                    )
                    return

                self.timeline.refresh()
                self.timeline.refresh_cursor()
                self.on_cursor_moved(
                    split_time,
                    self.timeline.total_duration()
                )
                return

        if not any(isinstance(item, AudioBlockItem) for item in selected):
            QMessageBox.warning(
                self,
                'Selecci?n',
                'Selecciona solamente un clip para dividirlo.'
            )
            return

        if self.timeline.split_at_cursor():
            self.timeline.refresh_cursor()
            self.on_cursor_moved(
                split_time,
                self.timeline.total_duration()
            )
            return

        QMessageBox.warning(
            self,
            'Posici?n inv?lida',
            'Coloca el cabezal dentro del clip para dividirlo.'
        )

    @recorded("Cambiar resolución")
    def set_project_resolution(self, width: int, height: int):
        new_w, new_h = int(width), int(height)
        if new_w <= 0 or new_h <= 0:
            return

        old_w, old_h = self.project.resolution
        if (new_w, new_h) == (int(old_w), int(old_h)):
            return

        if old_w > 0 and old_h > 0:
            scale_x = new_w / old_w
            scale_y = new_h / old_h
            for clip in self.project.clips:
                clip.x *= scale_x
                clip.y *= scale_y
                if clip.width is not None:
                    clip.width *= scale_x
                if clip.height is not None:
                    clip.height *= scale_y

        self.project.resolution = (new_w, new_h)

        if self.ui.preview._active_clips:
            self.ui.preview.show_layers(list(self.ui.preview._active_clips))
        elif self.project.clips:
            current_time = (
                self.timeline.cursor_x / self.timeline.pps
                if self.timeline.pps > 0 else 0.0
            )
            self.preview_clip_at(current_time, autoplay=self.playback.is_playing)

    def export_video(self):
        if not self.project.clips:
            QMessageBox.warning(self, 'Sin clips', 'Agrega al menos un clip primero.')
            return
        if not shutil.which('ffmpeg'):
            QMessageBox.critical(self, 'FFmpeg faltante', 'Instala FFmpeg: winget install Gyan.FFmpeg')
            return
        resolution_dialog = ExportResolutionDialog(self)
        if resolution_dialog.exec() != QDialog.DialogCode.Accepted:
            return

        selected_res = resolution_dialog.selected_resolution()

        path, _ = QFileDialog.getSaveFileName(self, 'Exportar MP4', 'output.mp4', 'MP4 (*.mp4)')
        if not path:
            return
        try:
            export_project(self.project, path, output_res=selected_res)
            QMessageBox.information(self, 'Listo', f'Exportado a:\n{path}')
        except Exception as e:
            QMessageBox.critical(self, 'Error al exportar', str(e))
if __name__ == '__main__':
    engine_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "engine", "out", "engine.dll"
    )

    _engine_dll_directory = os.add_dll_directory(
    os.path.dirname(engine_path)
    )

    engine = ctypes.CDLL(engine_path)

    engine.engine_init.restype = ctypes.c_int
    engine.engine_shutdown.restype = None
    engine.engine_version.restype = ctypes.c_char_p
    engine.frame_create.argtypes = [
        ctypes.c_int,
        ctypes.c_int
    ]
    engine.frame_create.restype = ctypes.POINTER(Frame)

    engine.frame_destroy.argtypes = [
        ctypes.POINTER(Frame)
    ]
    engine.frame_destroy.restype = None

    engine.frame_fill.argtypes = [
        ctypes.POINTER(Frame),
        ctypes.c_ubyte,
        ctypes.c_ubyte,
        ctypes.c_ubyte,
        ctypes.c_ubyte
    ]
    engine.frame_fill.restype = None

    engine.image_load.argtypes = [ctypes.c_char_p]
    engine.image_load.restype = ctypes.POINTER(Frame)

    engine.image_destroy.argtypes = [ctypes.POINTER(Frame)]
    engine.image_destroy.restype = None

    engine.image_draw_scaled.argtypes = [
        ctypes.POINTER(Frame),
        ctypes.POINTER(Frame),
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int
    ]
    engine.image_draw_scaled.restype = None

    if engine.engine_init() != 0:
        raise RuntimeError("No se pudo inicializar el motor C++")

    info("ENGINE", f"Version: {engine.engine_version().decode('utf-8')}")

    try:
        frame = engine.frame_create(640, 360)

        if not frame:
            raise RuntimeError("Framebuffer allocation failed")

        engine.frame_fill(frame, 255, 0, 0, 255)

        info("ENGINE", f"Dimensions: {frame.contents.width}x{frame.contents.height}")
        info("ENGINE", f"Stride: {frame.contents.stride}")
        info("ENGINE", f"First pixel: {list(frame.contents.pixels[:4])}")

        engine.frame_destroy(frame)

    except Exception:
        exception("ENGINE", "Framebuffer test failed")
        raise

    app = QApplication(sys.argv)

    try:
        win = MainWindow()
        win.show()
        sys.exit(app.exec())
    finally:
        engine.engine_shutdown()
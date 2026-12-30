import sys
import os
import uuid
import ctypes

from typing import Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QVBoxLayout,
    QLabel,
    QFileDialog,
    QMessageBox,
    QComboBox,
    QInputDialog,
    QDialog,
    QDialogButtonBox,
)

from ui.ui import EditorUI
from ui.media_card import MediaCard
from project.models import Clip, AudioClip, Project
from project.history import recorded
from timeline.items import ClipItem, AudioBlockItem
from timeline.timeline import TimelineView, fmt_time
from media.media import probe_info
from export.exporter import export_project
from playback.controller import PlaybackController
from runtime_paths import resource_path, ffmpeg_path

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
        self.project = Project()
        self.media_files = []
        self._probe_cache: dict[str, Tuple[float, str]] = {}
        self.ui = EditorUI(self)
        self.timeline = TimelineView(self.project, self.ui.preview, self.on_cursor_moved, self.preview_clip_at)
        self.playback = PlaybackController(parent=self, preview=self.ui.preview, get_project=lambda: self.project, get_timeline=lambda: self.timeline, on_time_changed=self.update_time_label, on_playing_changed=self.ui.play_btn.set_playing)
        self.timeline.on_history_applied = self._on_history_applied
        self.history.stack.cleanChanged.connect(
            lambda clean: setattr(self, 'project_modified', not clean)
        )
        self.timeline.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.project_modified = False
        self.history.stack.setClean()
        self.split_shortcut = QShortcut(QKeySequence('S'), self.timeline)
        self.split_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.split_shortcut.activated.connect(self.split_selected_clip)
        self.ui.timeline_layout.addWidget(self.timeline, 1)
        self.ui.finish_timeline()
        self._install_global_shortcuts()
        from ui.text_tool import install_text_tool
        install_text_tool(self)
        from ui.effects_panel import install_effects_panel
        install_effects_panel(self)
        from ui.workspace import install_workspace
        install_workspace(self)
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

    def new_project(self):
        if self.project_modified or self.media_files:
            answer = QMessageBox.question(
                self,
                'Nuevo proyecto',
                '¿Estás seguro de que quieres iniciar un nuevo proyecto? '
                'Se perderán los cambios no guardados.',
                QMessageBox.StandardButton.Yes |
                QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )

            if answer != QMessageBox.StandardButton.Yes:
                return

        self.playback.stop()

        self.project = Project()
        self.timeline.set_project(self.project)
        self.history.stack.setClean()

        self.media_files.clear()
        self.refresh_media_grid()
        self.preview_clip_at(0.0)
        self.update_time_label(0.0, self.timeline.total_duration())
        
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

    def mark_project_modified(self):
        self.project_modified = True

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
            columns = self.ui.media_grid.parentWidget().columns()
            self.ui.media_grid.addWidget(card, i // columns, i % columns)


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
            QMessageBox.warning(self, 'Medio no válido', str(exc))
            return

        self.media_files.append(path)
        self.refresh_media_grid()

    @recorded("Añadir medio a timeline")
    def add_to_timeline(self, path: str):
        if not path or not os.path.isfile(path):
            QMessageBox.warning(self, 'Archivo no encontrado', str(path))
            return

        try:
            duration, _ = self._get_probe(path)
        except Exception as exc:
            QMessageBox.warning(self, 'Medio no válido', str(exc))
            return

        start = self.timeline.total_duration()

        audio_extensions = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"}
        ext = os.path.splitext(path)[1].lower()

        if ext in audio_extensions:
            lane = self.timeline.editing.find_free_audio_lane(
                start, start + duration
            )

            self.project.num_audio_tracks = max(
                self.project.num_audio_tracks, lane + 1
            )

            audio = AudioClip(
                id=str(uuid.uuid4()),
                source_clip_id="",
                source=path,
                timeline_start=start,
                source_in=0.0,
                source_out=duration,
                track=lane,
            )

            self.project.audio_clips.append(audio)

        else:
            clip = Clip(
                id=str(uuid.uuid4()),
                source=path,
                timeline_start=start,
                source_in=0.0,
                source_out=duration,
            )

            if not self.timeline.editing.insert_clip(
                clip, track_index=0, allow_shift=True
            ):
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
            'Medios (*.mp4 *.mov *.mkv *.avi *.jpg *.jpeg *.png '
            '*.mp3 *.wav *.aac *.m4a *.flac *.ogg)'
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
        if not path:
            return False
        try:
            self.project.save(path)
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(self, 'No se pudo guardar', str(exc))
            return False
        self.history.stack.setClean()
        QMessageBox.information(self, 'Guardado', f'Proyecto guardado en:\n{path}')
        return True

    def _confirm_discard(self, action: str) -> bool:
        """True si se puede continuar sin perder cambios que el usuario quiera conservar."""
        overlay = getattr(self, 'text_overlay', None)
        if overlay is not None:
            overlay.finish_edit()   # un texto a medio editar también cuenta
        if not self.project_modified:
            return True
        box = QMessageBox(
            QMessageBox.Icon.Warning, 'Cambios sin guardar',
            f'¿Quieres guardar los cambios del proyecto antes de {action}?',
            parent=self,
        )
        save = box.addButton('Guardar', QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton('Descartar', QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton('Cancelar', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            return self.save_project()
        return clicked is discard

    def closeEvent(self, event):
        if self._confirm_discard('salir'):
            super().closeEvent(event)
        else:
            event.ignore()

    def load_project(self):
        # Antes del selector: si se elige Guardar, el archivo se abre ya actualizado.
        if not self._confirm_discard('abrir otro proyecto'):
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Abrir proyecto', '', 'Project (*.meproj *.json)')
        if not path:
            return
        try:
            project = Project.load(path)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            QMessageBox.critical(self, 'No se pudo abrir el proyecto', str(exc))
            return
        self.playback.stop()
        self.project = project
        self.media_files.clear()
        for clip in self.project.clips:
            source = os.path.abspath(clip.source)
            if os.path.isfile(source) and source not in self.media_files:
                self.media_files.append(source)
        for audio in self.project.audio_clips:
            source = os.path.abspath(audio.source)
            if os.path.isfile(source) and source not in self.media_files:
                self.media_files.append(source)
        self.timeline.set_project(self.project)
        self.history.clear()
        self.history.stack.setClean()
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

    def _finish_split(self, split_time, left_id, right_id, item_type):
        self.timeline.refresh()

        items = (
            self.timeline._items_by_audio_id
            if item_type == "audio"
            else self.timeline._items_by_clip_id
        )

        left_item = items.get(left_id)
        right_item = items.get(right_id)

        if left_item is not None:
            left_item.setSelected(False)

        if right_item is not None:
            right_item.setSelected(True)

        self.timeline.refresh_cursor()
        self.on_cursor_moved(
            split_time,
            self.timeline.total_duration()
        )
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
                self.on_cursor_moved(split_time, self.timeline.total_duration())
                return

            QMessageBox.warning(
                self,
                'Posición inválida',
                'Selecciona un clip o coloca el cabezal dentro de un clip para dividirlo.'
            )
            return

        if len(selected) == 1 and isinstance(selected[0], ClipItem):
            clip = selected[0].clip
            right_clip = self.timeline.editing.split_clip(clip, split_time)

            if right_clip is None:
                QMessageBox.warning(
                    self,
                    'Posición inválida',
                    'Coloca el cabezal dentro del clip para dividirlo.'
                )
                return

            self._finish_split(
                split_time, clip.id, right_clip.id, "clip"
            )
            return

        if len(selected) == 1 and isinstance(selected[0], AudioBlockItem):
            audio_item = selected[0]

            if audio_item.audio_clip_id:
                audio = next(
                    (a for a in self.project.audio_clips
                     if a.id == audio_item.audio_clip_id),
                    None,
                )

                right_audio = (
                    self.timeline.editing.split_audio(audio, split_time)
                    if audio is not None else None
                )

                if right_audio is None:
                    QMessageBox.warning(
                        self,
                        'Posición inválida',
                        'Coloca el cabezal dentro del clip para dividirlo.'
                    )
                    return

                self._finish_split(
                    split_time, audio.id, right_audio.id, "audio"
                )
                self.timeline._preview_at_cursor()
                return

            if audio_item.clip_id:
                clip = next(
                    (c for c in self.project.clips
                     if c.id == audio_item.clip_id),
                    None,
                )

                right_clip = (
                    self.timeline.editing.split_clip(clip, split_time)
                    if clip is not None else None
                )

                if right_clip is None:
                    QMessageBox.warning(
                        self,
                        'Posición inválida',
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
                'Selección',
                'Selecciona solamente un clip para dividirlo.'
            )
            return

        if self.timeline.split_at_cursor():
            self.timeline.refresh_cursor()
            self.on_cursor_moved(split_time, self.timeline.total_duration())
            return

        QMessageBox.warning(
            self,
            'Posición inválida',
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
        if not ffmpeg_path():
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
    engine_path = resource_path("engine", "out", "engine.dll")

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

    print(f"[ENGINE] Version: {engine.engine_version().decode('utf-8')}")

    app = QApplication(sys.argv)

    try:
        win = MainWindow()
        win.show()
        sys.exit(app.exec())
    finally:
        engine.engine_shutdown()

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget

import editor
from project.models import AudioClip, Clip, Project
from timeline.editing import TimelineEditing, overlaps
from timeline.timeline import TimelineView


def _get_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _DummyEngine:
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class _DummyPreview(QWidget):
    def __init__(self):
        super().__init__()
        self._active_clips = []
        self._video_frames = {}

    def _clip_key(self, clip):
        return clip.id

    def show_layers(self, *args, **kwargs):
        pass

    def clear_frame(self):
        pass

    def set_volume(self, *_args):
        pass


class TestAudioSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def _make_project(self):
        video = Clip(
            id="vid-1",
            source="video.mp4",
            timeline_start=0.0,
            source_in=0.0,
            source_out=12.0,
            track=0,
            audio_detached=True,
        )
        other_audio = AudioClip(
            id="aud-other",
            source_clip_id="vid-other",
            source="other.wav",
            timeline_start=12.0,
            source_in=0.0,
            source_out=4.0,
            volume=0.8,
            muted=False,
            track=1,
        )
        target_audio = AudioClip(
            id="aud-1",
            source_clip_id="vid-1",
            source="music.wav",
            timeline_start=2.0,
            source_in=1.5,
            source_out=9.5,
            volume=1.35,
            muted=True,
            track=1,
        )
        return Project(
            clips=[video],
            audio_clips=[target_audio, other_audio],
            num_audio_tracks=2,
        )

    def test_split_audio_center_preserves_properties_and_intervals(self):
        project = self._make_project()
        editing = TimelineEditing(project)
        target = project.audio_clips[0]
        other_audio = project.audio_clips[1]
        video = project.clips[0]

        orig_dur = target.duration
        split_sec = 5.0  # offset = 3.0 of 8.0

        right = editing.split_audio(target, split_sec)
        self.assertIsNotNone(right)
        self.assertEqual(len(project.audio_clips), 3)
        self.assertNotEqual(target.id, right.id)

        # Propiedades conservadas
        self.assertEqual(right.source, "music.wav")
        self.assertEqual(right.source_clip_id, "vid-1")
        self.assertAlmostEqual(right.volume, 1.35)
        self.assertTrue(right.muted)
        self.assertEqual(right.track, 1)
        self.assertEqual(target.track, 1)

        # Intervalos temporales y de origen
        self.assertAlmostEqual(target.timeline_start, 2.0)
        self.assertAlmostEqual(target.source_in, 1.5)
        self.assertAlmostEqual(target.source_out, 4.5)
        self.assertAlmostEqual(target.duration, 3.0)

        self.assertAlmostEqual(right.timeline_start, 5.0)
        self.assertAlmostEqual(right.source_in, 4.5)
        self.assertAlmostEqual(right.source_out, 9.5)
        self.assertAlmostEqual(right.duration, 5.0)

        self.assertAlmostEqual(target.duration + right.duration, orig_dur)
        self.assertFalse(
            overlaps(
                target.timeline_start,
                target.timeline_start + target.duration,
                right.timeline_start,
                right.timeline_start + right.duration,
            )
        )
        self.assertFalse(
            overlaps(
                right.timeline_start,
                right.timeline_start + right.duration,
                other_audio.timeline_start,
                other_audio.timeline_start + other_audio.duration,
            )
        )

        # Otros clips sin alterar
        self.assertAlmostEqual(other_audio.timeline_start, 12.0)
        self.assertAlmostEqual(other_audio.duration, 4.0)
        self.assertAlmostEqual(video.timeline_start, 0.0)
        self.assertAlmostEqual(video.duration, 12.0)

    def test_split_audio_near_edges_and_invalid_positions(self):
        project = self._make_project()
        editing = TimelineEditing(project)
        target = project.audio_clips[0]

        # Posiciones invalidas (fuera o <= 0.001s del borde)
        for bad_sec in (1.0, 2.0, 2.0005, 9.9995, 10.0, 11.0):
            self.assertIsNone(editing.split_audio(target, bad_sec))
            self.assertEqual(len(project.audio_clips), 2)
            self.assertAlmostEqual(target.source_in, 1.5)
            self.assertAlmostEqual(target.source_out, 9.5)

        # Posiciones validas cerca de los extremos (> 0.001s)
        right = editing.split_audio(target, 2.01)
        self.assertIsNotNone(right)
        self.assertAlmostEqual(target.duration, 0.01, places=6)
        self.assertAlmostEqual(right.duration, 7.99, places=6)
        self.assertAlmostEqual(target.duration + right.duration, 8.0, places=6)

        right2 = editing.split_audio(right, 9.99)
        self.assertIsNotNone(right2)
        self.assertAlmostEqual(right.duration, 7.98, places=6)
        self.assertAlmostEqual(right2.duration, 0.01, places=6)
        self.assertAlmostEqual(
            target.duration + right.duration + right2.duration, 8.0, places=6
        )

    def test_timeline_split_selected_audio_item_and_visual_items(self):
        project = self._make_project()
        preview = _DummyPreview()
        timeline = TimelineView(project, preview, lambda *_: None, lambda *_: None)
        timeline.refresh()

        audio_item = timeline._items_by_audio_id["aud-1"]
        audio_item.setSelected(True)
        timeline.cursor_x = 6.0 * timeline.pps  # mitad de [2.0, 10.0]

        ok = timeline.split_at_cursor()
        self.assertTrue(ok)
        self.assertEqual(len(project.audio_clips), 3)
        self.assertEqual(len(timeline._items_by_audio_id), 3)
        self.assertEqual(len(project.clips), 1)  # video seleccionado NO fue dividido

        left_ac = project.audio_clips[0]
        right_ac = project.audio_clips[1]
        left_item = timeline._items_by_audio_id[left_ac.id]
        right_item = timeline._items_by_audio_id[right_ac.id]

        self.assertFalse(left_item.isSelected())
        self.assertTrue(right_item.isSelected())
        self.assertAlmostEqual(left_item.pos().x(), 2.0 * timeline.pps, places=3)
        self.assertAlmostEqual(right_item.pos().x(), 6.0 * timeline.pps, places=3)
        self.assertAlmostEqual(left_item.rect().width(), 4.0 * timeline.pps, places=2)
        self.assertAlmostEqual(right_item.rect().width(), 4.0 * timeline.pps, places=2)
        self.assertEqual(left_item.track_index, 1)
        self.assertEqual(right_item.track_index, 1)
        self.assertAlmostEqual(left_item.source_in, 1.5)
        self.assertAlmostEqual(left_item.source_out, 5.5)
        self.assertAlmostEqual(right_item.source_in, 5.5)
        self.assertAlmostEqual(right_item.source_out, 9.5)

    def test_selected_audio_outside_cursor_does_not_split_other_clips(self):
        project = self._make_project()
        preview = _DummyPreview()
        timeline = TimelineView(project, preview, lambda *_: None, lambda *_: None)
        timeline.refresh()

        # Seleccionar other_audio [12, 16] pero poner cursor dentro de video/target_audio en 5.0
        timeline._items_by_audio_id["aud-other"].setSelected(True)
        timeline.cursor_x = 5.0 * timeline.pps

        ok = timeline.split_at_cursor()
        self.assertFalse(ok)
        self.assertEqual(len(project.audio_clips), 2)
        self.assertEqual(len(project.clips), 1)

    def test_mainwindow_key_s_splits_selected_audio_and_unselected_at_cursor(self):
        editor.engine = _DummyEngine()
        with patch("playback.controller.NakoAudioPlayer", return_value=_DummyEngine()):
            win = editor.MainWindow()
        try:
            win.project = self._make_project()
            win.timeline.project = win.project
            win.timeline.editing.project = win.project
            win.timeline.refresh()

            # 1) Audio seleccionado + tecla S (via split_shortcut / split_selected_clip)
            audio_item = win.timeline._items_by_audio_id["aud-1"]
            audio_item.setSelected(True)
            win.timeline.cursor_x = 4.5 * win.timeline.pps

            with patch.object(QMessageBox, "warning") as warn_mock:
                win.split_shortcut.activated.emit()
                warn_mock.assert_not_called()

            self.assertEqual(len(win.project.audio_clips), 3)
            self.assertEqual(len(win.project.clips), 1)
            left_ac, right_ac = win.project.audio_clips[0], win.project.audio_clips[1]
            self.assertAlmostEqual(left_ac.duration, 2.5)
            self.assertAlmostEqual(right_ac.duration, 5.5)
            self.assertTrue(win.timeline._items_by_audio_id[right_ac.id].isSelected())

            # 2) Sin seleccion, cabezal sobre el segmento derecho en 7.0
            win.timeline.scene.clearSelection()
            win.timeline.cursor_x = 7.0 * win.timeline.pps
            # Ajustar video fuera de 7.0 para aislar audio bajo cabezal
            win.project.clips[0].source_out = 4.0
            win.timeline.refresh()

            with patch.object(QMessageBox, "warning") as warn_mock:
                win.split_selected_clip()
                warn_mock.assert_not_called()

            self.assertEqual(len(win.project.audio_clips), 4)
            self.assertAlmostEqual(win.project.audio_clips[1].duration, 2.5)
            self.assertAlmostEqual(win.project.audio_clips[2].duration, 3.0)

            # 3) Comportamiento de video intacto al seleccionar ClipItem
            win.timeline.scene.clearSelection()
            win.timeline._items_by_clip_id["vid-1"].setSelected(True)
            win.timeline.cursor_x = 2.0 * win.timeline.pps
            with patch.object(QMessageBox, "warning") as warn_mock:
                win.split_selected_clip()
                warn_mock.assert_not_called()

            self.assertEqual(len(win.project.clips), 2)
            self.assertAlmostEqual(win.project.clips[0].duration, 2.0)
            self.assertAlmostEqual(win.project.clips[1].duration, 2.0)

            # 4) TimelineView.keyPressEvent(Key_S)
            win.timeline.scene.clearSelection()
            win.timeline._items_by_audio_id[left_ac.id].setSelected(True)
            win.timeline.cursor_x = 3.0 * win.timeline.pps
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.NoModifier)
            win.timeline.keyPressEvent(ev)
            self.assertTrue(ev.isAccepted())
            self.assertEqual(len(win.project.audio_clips), 5)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()


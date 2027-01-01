"""Copiar, cortar y pegar en la timeline con pulsaciones de teclado reales."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from project.models import AudioClip, Clip, Project, TextClip
from timeline.timeline import TimelineView

APP = QApplication.instance() or QApplication([])
CTRL = Qt.KeyboardModifier.ControlModifier


class ClipboardTests(unittest.TestCase):
    def setUp(self):
        p = self.project = Project()
        p.clips += [
            Clip("v", "a.mp4", 0.0, 1.0, 5.0, volume=0.5, x=10.0, rotation=15.0,
                 effects=[{"id": "x", "instance": "1", "params": {"a": 1}}]),
            Clip("i", "a.png", 6.0, 0.0, 2.0),
        ]
        p.audio_clips.append(AudioClip("a", "v", "a.wav", 1.0, 0.0, 3.0, volume=0.3, track=0))
        p.text_clips.append(TextClip(id="t", timeline_start=2.0, duration=2.0, text="Hola"))
        self.view = TimelineView(p, None, lambda *a: None, lambda *a, **k: None)
        self.view.resize(1600, 600)
        self.addCleanup(self.view.close)

    def select(self, *ids):
        self.view.scene.clearSelection()
        for table in (self.view._items_by_clip_id, self.view._items_by_audio_id,
                      self.view._items_by_text_id, self.view._items_by_transition_id):
            for item_id, item in table.items():
                if item_id in ids:
                    item.setSelected(True)

    def key(self, key):
        QTest.keyClick(self.view, key, CTRL)

    def at(self, seconds):
        self.view.cursor_x = seconds * self.view.pps

    def new(self, items, *old):
        return [it for it in items if it.id not in old]

    def test_copy_paste_keeps_properties_and_spacing(self):
        self.select("v", "i", "a", "t")
        self.key(Qt.Key.Key_C)
        self.at(20.0)
        self.key(Qt.Key.Key_V)
        p = self.project
        video, image = self.new(p.clips, "v", "i")
        audio, = self.new(p.audio_clips, "a")
        text, = self.new(p.text_clips, "t")
        self.assertEqual([x.timeline_start for x in (video, image, audio, text)],
                         [20.0, 26.0, 21.0, 22.0])
        original = p.clips[0]
        for name in ("source", "source_in", "source_out", "volume", "x", "rotation",
                     "track", "effects"):
            self.assertEqual(getattr(video, name), getattr(original, name), name)
        video.effects[0]["params"]["a"] = 2
        self.assertEqual(original.effects[0]["params"]["a"], 1)
        self.assertEqual(audio.source_clip_id, video.id)
        self.assertEqual(audio.volume, 0.3)
        self.assertEqual(text.text, "Hola")
        self.assertEqual(original.timeline_start, 0.0)

    def test_paste_over_existing_moves_block_without_overlap(self):
        self.select("v", "a")
        self.key(Qt.Key.Key_C)
        self.at(2.0)
        self.key(Qt.Key.Key_V)
        self.key(Qt.Key.Key_V)
        clips = sorted(self.project.clips, key=lambda c: c.timeline_start)
        for left, right in zip(clips, clips[1:]):
            self.assertGreaterEqual(right.timeline_start, left.timeline_start + left.duration - 1e-6)
        ids = {c.id for c in self.project.clips + self.project.audio_clips}
        self.assertEqual(len(ids), 7)
        first_video = self.new(self.project.clips, "v", "i")[0]
        first_audio = self.new(self.project.audio_clips, "a")[0]
        self.assertAlmostEqual(first_audio.timeline_start - first_video.timeline_start, 1.0)

    def test_cut_paste_and_undo_redo(self):
        self.select("v", "a", "t")
        self.key(Qt.Key.Key_X)
        p = self.project
        self.assertEqual([c.id for c in p.clips], ["i"])
        self.assertEqual((p.audio_clips, p.text_clips), ([], []))
        self.at(10.0)
        self.key(Qt.Key.Key_V)
        self.assertEqual((len(p.clips), len(p.audio_clips), len(p.text_clips)), (2, 1, 1))
        history = self.view.history
        self.assertEqual(history.stack.count(), 2)
        history.undo()
        self.assertEqual(len(p.clips), 1)
        history.undo()
        self.assertEqual({c.id for c in p.clips}, {"v", "i"})
        self.assertEqual([a.id for a in p.audio_clips], ["a"])
        self.assertEqual([t.id for t in p.text_clips], ["t"])
        history.redo()
        history.redo()
        self.assertEqual((len(p.clips), len(p.audio_clips), len(p.text_clips)), (2, 1, 1))

    def test_transition_travels_with_both_clips(self):
        self.project.clips[1].timeline_start = 4.0
        self.view.refresh()
        tr = self.view.editing.add_transition("video", "v", "i", duration=1.0)
        self.assertIsNotNone(tr)
        self.view.refresh()
        self.select("v", "i")
        self.key(Qt.Key.Key_C)
        self.at(20.0)
        self.key(Qt.Key.Key_V)
        self.assertEqual(len(self.project.transitions), 2)
        copied = self.project.transitions[1]
        self.assertNotIn(copied.from_clip_id, ("v", "i"))
        self.assertAlmostEqual(copied.timeline_start, tr.timeline_start + 20.0)

    def test_nothing_selected_changes_nothing(self):
        self.select()
        for key in (Qt.Key.Key_C, Qt.Key.Key_X, Qt.Key.Key_V):
            self.key(key)
        self.assertEqual(len(self.project.clips), 2)
        self.assertEqual(self.view.history.stack.count(), 0)

    def test_missing_audio_lane_is_recreated(self):
        self.project.num_audio_tracks = 2
        self.project.audio_clips[0].track = 1
        self.view.refresh()
        self.select("a")
        self.key(Qt.Key.Key_X)
        self.view.remove_audio_track()
        self.key(Qt.Key.Key_V)
        self.assertEqual(self.project.num_audio_tracks, 2)
        self.assertEqual(self.project.audio_clips[0].track, 1)


if __name__ == "__main__":
    unittest.main()

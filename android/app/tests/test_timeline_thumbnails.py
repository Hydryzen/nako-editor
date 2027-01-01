"""Miniaturas solo para lo visible, caché limitada y repintado de la onda."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication

import media.media as media
import timeline.items as items
from media.waveform import signaler
from project.models import AudioClip, Clip, Project
from timeline.timeline import TimelineView

app = QApplication.instance() or QApplication([])


class ThumbnailTests(unittest.TestCase):
    def view(self, project):
        requested = []
        patcher = mock.patch.object(
            items, "get_thumb_async",
            lambda path, t, *a: (requested.append(t), QPixmap())[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        view = TimelineView(project, None, lambda *a: None, lambda *a, **k: None)
        view.resize(1200, 400)
        view.show()
        self.addCleanup(view.close)
        app.processEvents()
        return view, requested

    def test_long_clip_only_requests_visible_thumbnails(self):
        view, requested = self.view(Project(clips=[Clip("a", "a.mp4", 0, 0, 600)]))
        view.set_zoom(8.0)
        view.horizontalScrollBar().setValue(0)
        app.processEvents()
        requested.clear()
        view.viewport().grab()
        self.assertTrue(requested)
        self.assertLess(len(requested), 20)

    def test_extending_left_requests_earlier_frames(self):
        clip = Clip("a", "a.mp4", 10.0, 10.0, 20.0)
        view, requested = self.view(Project(clips=[clip]))
        clip.timeline_start, clip.source_in = 2.0, 2.0
        view.refresh()
        requested.clear()
        view.viewport().grab()
        self.assertLess(min(requested), 3.0)

    def test_image_clip_uses_a_single_thumbnail(self):
        view, requested = self.view(Project(clips=[Clip("a", "a.png", 0, 0, 20)]))
        requested.clear()
        view.viewport().grab()
        self.assertEqual(set(requested), {0.0})

    def test_cache_is_bounded(self):
        self.addCleanup(media._thumb_cache.clear)
        with mock.patch.object(media, "THUMB_CACHE_LIMIT", 3):
            for i in range(5):
                media.cache_thumbnail(("a", i, 1, 1), QImage())
            self.assertEqual([k[1] for k in media._thumb_cache], [2, 3, 4])

    def test_waveform_ready_repaints_matching_audio(self):
        audio = AudioClip("x", "", "a.mp3", 0.0, 0.0, 5.0, track=0)
        view, _ = self.view(Project(audio_clips=[audio]))
        item = view._items_by_audio_id["x"]
        with mock.patch.object(item, "update") as update:
            signaler.ready.emit("otro.mp3")
            signaler.ready.emit("a.mp3")
        self.assertEqual(update.call_count, 1)


if __name__ == "__main__":
    unittest.main()

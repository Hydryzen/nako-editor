"""El preview no debe repetir trabajo cuando la imagen no cambia."""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from effects import stack
from media.media import PreviewWidget
from playback.controller import PlaybackController
from project.models import Clip

app = QApplication.instance() or QApplication([])


class ImageCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "a.png")
        self.write("red", 64)
        self.preview = PreviewWidget(None, lambda: (320, 180))
        self.clip = Clip("i", self.path, 0.0, 0.0, 5.0)

    def write(self, color, size):
        image = QImage(size, size, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        image.save(self.path)

    def test_decodes_once_until_file_changes(self):
        with mock.patch.object(self.preview, "_load_image_qimage",
                               wraps=self.preview._load_image_qimage) as load:
            for _ in range(5):
                self.preview.show_layers([self.clip])
            self.assertEqual(load.call_count, 1)
            self.write("blue", 96)
            self.preview.show_layers([self.clip])
            self.assertEqual(load.call_count, 2)
        self.assertEqual(self.preview._canvas.pixelColor(160, 90), QColor("blue"))

    def test_clear_frame_releases_images(self):
        self.preview.show_layers([self.clip])
        self.preview.clear_frame()
        self.assertEqual(self.preview._image_cache, {})


class RedrawTests(unittest.TestCase):
    def renders(self, effects):
        clip = Clip("v", "a.mp4", 0.0, 0.0, 5.0, effects=effects)
        preview = mock.Mock(_video_frames={})
        preview._clip_key = lambda c: c.id
        controller = SimpleNamespace(
            preview=preview, engine=mock.Mock(), _clip_indices={}, _layer_ids=[],
            _pending=set(), _last_effects={},
            _apply_audio_transition_gains=lambda t: None,
            _active_clips=lambda t: [clip],
            _layer_effects_at=lambda t, active: {},
        )
        for i in range(10):
            PlaybackController._show(controller, i * 0.015)
        return preview.show_layers.call_count

    def test_static_layers_are_not_redrawn_every_tick(self):
        self.assertEqual(self.renders([]), 1)

    def test_animated_effects_are_redrawn(self):
        clip = SimpleNamespace(effects=[])
        stack.add_effect(clip, "brightness")
        stack.set_animation(clip, clip.effects[0]["id"], "value",
                            {"enabled": True, "type": "sine", "speed": 1.0,
                             "amplitude": 20.0, "phase": 0.0})
        self.assertTrue(stack.has_animations(clip.effects))
        self.assertEqual(self.renders(clip.effects), 10)


if __name__ == "__main__":
    unittest.main()

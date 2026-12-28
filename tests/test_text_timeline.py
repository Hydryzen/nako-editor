import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import editor
from project.models import Project

LEFT = Qt.MouseButton.LeftButton


class _Engine:
    ENDED = 3
    position = 0.0
    state = 0

    def pop_errors(self):
        return []

    def clip_frame(self, *_a, **_k):
        return None

    def probe(self, _path):
        return {"has_audio": False}

    def __getattr__(self, _name):
        return lambda *a, **k: None


class TestTextTimeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        editor.engine = _Engine()
        with patch("playback.controller.NakoAudioPlayer", return_value=_Engine()):
            self.win = editor.MainWindow()
        self.win.resize(1450, 900)
        self.win.show()
        self.app.processEvents()
        self.tl = self.win.timeline
        self.top = self.tl.track_y(0)
        self.clip = self.win.text_overlay.add_text()
        self.app.processEvents()

    def tearDown(self):
        self.win.playback.stop()
        self.win.close()

    def point(self, clip, fraction=0.5):
        item = self.tl._items_by_text_id[clip.id]
        scene = item.mapToScene(item.rect().width() * fraction, item.rect().height() / 2)
        return self.tl.mapFromScene(scene)

    def drag(self, start, dx):
        view = self.tl.viewport()
        QTest.mousePress(view, LEFT, pos=start)
        QTest.mouseMove(view, start + QPoint(dx // 2, 0))
        QTest.mouseMove(view, start + QPoint(dx, 0))
        QTest.mouseRelease(view, LEFT, pos=start + QPoint(dx, 0))

    def test_pista_encima_del_video_y_duracion(self):
        item = self.tl._items_by_text_id[self.clip.id]
        self.assertGreater(self.tl.track_y(0), self.top)
        self.assertLess(item.pos().y(), self.tl.track_y(0))
        self.assertTrue(item.isSelected())
        self.assertAlmostEqual(self.tl.total_duration(), 5.0)

    def test_mover_es_un_comando_y_se_deshace(self):
        count = self.tl.history.stack.count()
        self.drag(self.point(self.clip), int(2 * self.tl.pps))
        self.assertAlmostEqual(self.clip.timeline_start, 2.0, delta=0.2)
        self.assertEqual(self.tl.history.stack.count(), count + 1)
        self.tl.history.undo()
        self.assertEqual(self.clip.timeline_start, 0.0)

    def test_recortar_borde_derecho(self):
        start = self.point(self.clip, 1.0) - QPoint(3, 0)
        self.drag(start, -int(2 * self.tl.pps))
        self.assertAlmostEqual(self.clip.duration, 3.0, delta=0.2)

    def test_cortar_eliminar_deshacer(self):
        self.tl.cursor_x = 2.0 * self.tl.pps
        self.assertTrue(self.tl.split_at_cursor())
        self.assertEqual(len(self.win.project.text_clips), 2)
        self.tl.scene.clearSelection()
        self.tl._items_by_text_id[self.clip.id].setSelected(True)
        self.tl.delete_selected()
        self.assertEqual(len(self.tl._items_by_text_id), 1)
        self.tl.history.undo()
        self.assertEqual(len(self.tl._items_by_text_id), 2)

    def test_otro_proyecto_limpia_la_pista(self):
        self.win.project = Project()
        self.tl.set_project(self.win.project)
        self.win.text_overlay.sync()
        self.assertEqual(self.tl._items_by_text_id, {})
        self.assertIsNone(self.win.text_overlay.selected_id)
        self.assertEqual(self.tl.track_y(0), self.top)


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from media.media import ThumbnailWorker
from project.models import Clip, Project
from timeline.timecode import ruler_label
from timeline.timeline import ZOOM_MAX, ZOOM_MIN, TimelineView


class RulerAndZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Sin hilos de miniaturas: seguirían vivos al terminar las pruebas.
        patcher = mock.patch("timeline.items.get_thumb_async", return_value=QPixmap())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_worker_survives_a_closed_application(self):
        worker = ThumbnailWorker(("no_existe.mp4", 0.0, 160, 90))
        shiboken6.delete(worker.signals)
        worker.run()

    def make_view(self, seconds):
        project = Project(clips=[Clip("a", "a.mp4", 0.0, 0.0, float(seconds))])
        view = TimelineView(project, None, lambda *a: None, lambda *a, **k: None)
        view.resize(1200, 300)
        view.show()
        self.app.processEvents()
        self.addCleanup(view.close)
        return view

    def test_labels_do_not_repeat_with_subsecond_steps(self):
        for step in (0.1, 0.2, 0.5, 1.0, 5.0):
            labels = [ruler_label(i * step, step) for i in range(700)]
            self.assertEqual(len(labels), len(set(labels)), step)
        self.assertEqual(ruler_label(60.5, 0.5), "1:00.5")

    def test_scene_fills_the_view(self):
        view = self.make_view(2)
        for zoom in (ZOOM_MIN, 1.0):
            view.set_zoom(zoom)
            self.app.processEvents()
            self.assertGreaterEqual(view.sceneRect().width(), view.viewport().width())
        view.resize(1600, 500)
        self.app.processEvents()
        self.assertGreaterEqual(view.sceneRect().width(), view.viewport().width())
        self.assertGreaterEqual(view.sceneRect().height(), view.viewport().height())

    def test_buttons_keep_the_playhead_in_place(self):
        view = self.make_view(120)
        view.cursor_x = 10.0 * view.pps
        before = view.cursor_x - view.horizontalScrollBar().value()
        for _ in range(8):
            view.zoom_in()
        self.assertAlmostEqual(view.cursor_x - view.horizontalScrollBar().value(), before, delta=2)
        self.assertEqual(view.zoom, min(ZOOM_MAX, 1.25 ** 8))

    def test_fit_shows_a_long_project(self):
        view = self.make_view(900)
        view.zoom_fit()
        self.app.processEvents()
        self.assertLessEqual(900 * view.pps, view.viewport().width())


if __name__ == "__main__":
    unittest.main()

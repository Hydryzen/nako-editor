import os
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QStackedWidget

from export.text_overlay import append_text_overlays, remove_text_temp
from project.history import History, State, restore_model, snapshot_model
from project.models import Project
from ui.text_tool import install_text_tool

LEFT = Qt.MouseButton.LeftButton


class _Preview(QLabel):
    def _get_pixmap_rect(self):
        return None


class TestTextTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        preview = _Preview()
        preview.resize(960, 540)
        stack = QStackedWidget()
        self.window = SimpleNamespace(project=Project(), ui=SimpleNamespace(preview=preview, stack=stack))
        history = History(
            lambda: State(snapshot_model(self.window.project), {}, frozenset()),
            lambda s: restore_model(self.window.project, s.model),
        )
        self.window.timeline = SimpleNamespace(history=history, cursor_x=0.0, pps=100.0)
        self.overlay = install_text_tool(self.window)
        preview.show()

    def test_boton_crea_texto_y_respeta_rango(self):
        self.window.add_text_button.click()
        clip = self.window.project.text_clips[0]
        self.assertEqual(self.overlay.selected(), clip)
        self.window.timeline.cursor_x = 500.0       # 5 s: fuera del rango [0, 5)
        self.assertEqual(self.overlay.visible_clips(), [])

    def test_textos_simultaneos_no_comparten_carril(self):
        first, second = self.overlay.add_text(), self.overlay.add_text()
        self.assertNotEqual(first.track, second.track)

    def test_arrastre_es_un_solo_comando(self):
        clip = self.overlay.add_text()
        stack = self.window.timeline.history.stack
        count = stack.count()
        start = self.overlay.box(clip).center().toPoint() + QPoint(20, 10)
        QTest.mousePress(self.overlay, LEFT, pos=start)
        QTest.mouseMove(self.overlay, start + QPoint(30, 0))
        QTest.mouseMove(self.overlay, start + QPoint(60, 0))
        QTest.mouseRelease(self.overlay, LEFT, pos=start + QPoint(60, 0))
        self.assertEqual((stack.count(), clip.x), (count + 1, 120.0))
        self.window.timeline.history.undo()
        self.assertEqual(clip.x, 0.0)

    def test_edicion_y_cambio_de_proyecto(self):
        clip = self.overlay.add_text()
        self.overlay.start_edit()
        self.overlay.editor.setPlainText("Hola")
        self.overlay.finish_edit()
        self.assertEqual(clip.text, "Hola")
        self.window.project = Project()
        self.overlay.sync()
        self.assertIsNone(self.overlay.selected_id)

    @unittest.skipUnless(shutil.which("ffmpeg"), "sin ffmpeg")
    def test_exportacion_con_ffmpeg(self):
        clip = self.overlay.add_text()
        clip.text, clip.color, clip.font_size = "MMMM", "#FF0000", 300.0
        clip.width, clip.height, clip.duration = 1600.0, 600.0, 1.0
        inputs, filters = [], ["color=c=black:s=1920x1080:r=10:d=2[base0]"]
        label, folder = append_text_overlays(self.window.project, inputs, filters, "base0", 0, 2.0, 10)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                def red_pixels(t):
                    out = os.path.join(tmp, f"{t}.png")
                    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filters),
                                    "-map", f"[{label}]", "-ss", str(t), "-frames:v", "1", out], check=True)
                    img = QImage(out)
                    return sum(QColor(img.pixel(x, y)).red() > 150
                               for x in range(0, 1920, 8) for y in range(0, 1080, 8))
                self.assertGreater(red_pixels(0.5), 0)
                self.assertEqual(red_pixels(1.5), 0)
        finally:
            remove_text_temp(folder)


if __name__ == "__main__":
    unittest.main()

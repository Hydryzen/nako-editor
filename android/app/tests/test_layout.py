import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow

from media.media import PreviewWidget
from ui.ui import EditorUI
from ui.workspace import install_workspace

APP = QApplication.instance() or QApplication([])


class _Window(QMainWindow):
    """Ventana mínima: las acciones del editor no intervienen en la disposición."""

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.settings = QSettings(os.path.join(self.folder.name, "l.ini"), QSettings.Format.IniFormat)

    def build(self):
        from project.models import Project
        window = _Window()
        window.engine, window.project = None, Project()
        window.ui = EditorUI(window)
        window.ui.finish_timeline()
        window.resize(1400, 850)
        window.show()
        workspace = install_workspace(window, self.settings)
        for _ in range(3):
            APP.processEvents()
        return window, workspace

    def test_preview_follows_its_size(self):
        preview = PreviewWidget()
        preview.resize(400, 225)
        preview.show()
        image = QImage(1920, 1080, QImage.Format.Format_RGBA8888)
        image.fill(0xFF00D9EE)
        preview._display_canvas_image(image)
        for width, height in ((900, 500), (300, 170)):
            preview.resize(width, height)
            APP.processEvents()
            shown = preview.pixmap()
            self.assertGreaterEqual(max(shown.width() - width + 8, shown.height() - height + 8), -1)
            self.assertLessEqual(shown.width(), width)
            self.assertLessEqual(shown.height(), height)

    def test_click_on_active_section_folds_the_tool_panel(self):
        window, workspace = self.build()
        button = window.ui.rail_buttons["media"]
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertFalse(workspace.panel_visible("drawer"))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertTrue(workspace.panel_visible("drawer"))
        window.close()

    def test_panels_resize_hide_maximize_and_persist(self):
        window, workspace = self.build()
        ui = window.ui
        ui.workspace_splitter.setSizes([420, 560, 400])
        APP.processEvents()
        self.assertGreater(ui.drawer.width(), 350)          # antes tenía tope de 300
        workspace.set_panel_visible("properties", False)
        workspace.toggle_preview()
        self.assertTrue(ui.timeline_full_wrap.isHidden() and ui.drawer.isHidden())
        workspace.toggle_preview()
        self.assertFalse(ui.drawer.isHidden())
        self.assertTrue(ui.right_rail.isHidden())
        workspace.save()
        other, restored = self.build()
        self.assertFalse(restored.panel_visible("properties"))
        restored.reset()
        self.assertTrue(restored.panel_visible("properties"))
        window.close()
        other.close()


if __name__ == "__main__":
    unittest.main()

"""Seguridad de los datos del proyecto y arranque sin herramientas de depuración."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

from project.models import Clip, Project


class ProjectFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "p.meproj"

    def test_save_and_load(self):
        Project(clips=[Clip("a", "a.mp4", 0.0, 0.0, 2.0)]).save(str(self.path))
        self.assertEqual(Project.load(str(self.path)).clips[0].id, "a")
        self.assertEqual(os.listdir(self.folder), ["p.meproj"])

    def test_failed_save_keeps_previous_file(self):
        Project().save(str(self.path))
        before = self.path.read_bytes()
        with mock.patch("project.models.os.replace", side_effect=OSError("disco lleno")):
            with self.assertRaises(OSError):
                Project(fps=60).save(str(self.path))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(os.listdir(self.folder), ["p.meproj"])

    def test_invalid_files_raise(self):
        for content in ("{roto", "[1, 2]"):
            self.path.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                Project.load(str(self.path))


class OpenProjectTests(unittest.TestCase):
    def test_cancel_keeps_current_project(self):
        import editor
        window = mock.Mock()
        window._confirm_discard.return_value = False
        with mock.patch.object(editor.QFileDialog, "getOpenFileName") as dialog:
            editor.MainWindow.load_project(window)
        dialog.assert_not_called()
        window.playback.stop.assert_not_called()


class StartupTests(unittest.TestCase):
    def test_editor_imports_without_debug_tools(self):
        code = ("import sys\n"
                "sys.modules['debugger'] = sys.modules['wcwidth'] = None\n"
                "import editor\n")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

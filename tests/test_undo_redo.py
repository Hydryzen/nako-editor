import os
import tempfile
import unittest
from dataclasses import asdict
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QPushButton

import editor
from project.models import AudioClip, Clip, Project

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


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


class TestUndoRedo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.image = os.path.join(cls.tmp.name, "img.png")
        picture = QImage(320, 180, QImage.Format.Format_RGBA8888)
        picture.fill(QColor("red"))
        picture.save(cls.image)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        editor.engine = _Engine()
        with patch("playback.controller.NakoAudioPlayer", return_value=_Engine()):
            self.win = editor.MainWindow()
        self.win.resize(1450, 900)
        self.win.show()
        self.win.activateWindow()
        self.tl = self.win.timeline
        self.history = self.win.history
        self.load(self.make_project())

    def tearDown(self):
        self.win.playback.close()
        self.win.close()
        self.win.deleteLater()

    def make_project(self):
        def clip(i, start, length, **kw):
            return Clip(id=i, source=self.image, timeline_start=start,
                        source_in=1.0, source_out=1.0 + length, **kw)
        audio = AudioClip(id="a1", source_clip_id="x", source="music.wav",
                          timeline_start=1.0, source_in=0.0, source_out=3.0, track=0)
        return Project(clips=[clip("v1", 0.0, 4.0), clip("v2", 6.0, 3.0)],
                       audio_clips=[audio])

    def load(self, project):
        self.win.project = project
        self.tl.set_project(project)
        self.tl.centerOn(0, 0)
        self.app.processEvents()

    # ------------------------------------------------------------ utilidades

    def state(self):
        return asdict(self.win.project)

    def item(self, item_id):
        return {**self.tl._items_by_clip_id, **self.tl._items_by_audio_id}[item_id]

    def at(self, item_id, fx=0.5, fy=0.3):
        item = self.item(item_id)
        r = item.rect()
        return self.tl.mapFromScene(item.mapToScene(QPointF(r.width() * fx, r.height() * fy)))

    def drag(self, start, dx, dy=0, modifiers=Qt.KeyboardModifier.NoModifier, widget=None):
        widget = widget or self.tl.viewport()
        QTest.mousePress(widget, LEFT, modifiers, start)
        for step in (0.3, 0.6, 1.0):
            QTest.mouseMove(widget, start + QPoint(int(dx * step), int(dy * step)))
        QTest.mouseRelease(widget, LEFT, modifiers, start + QPoint(int(dx), int(dy)))

    def assertSynced(self):
        p = self.win.project
        self.assertEqual(set(self.tl._items_by_clip_id), {c.id for c in p.clips})
        self.assertEqual(set(self.tl._items_by_audio_id), {a.id for a in p.audio_clips})
        for obj in [*p.clips, *p.audio_clips]:
            item = self.item(obj.id)
            self.assertAlmostEqual(item.pos().x(), obj.timeline_start * self.tl.pps, places=3)
            self.assertAlmostEqual(item.rect().width(), obj.duration * self.tl.pps, places=2)
            self.assertAlmostEqual(item.volume, obj.volume)

    def check(self, operation):
        """Ejecuta, deshace y rehace: estado exacto, mismos objetos, una entrada."""
        before = self.state()
        objects = [*self.win.project.clips, *self.win.project.audio_clips]
        index = self.history.stack.index()
        operation()
        after = self.state()
        self.assertNotEqual(before, after, "la operación no cambió nada")
        self.assertEqual(self.history.stack.index(), index + 1)
        self.history.undo()
        self.assertEqual(self.state(), before)
        self.assertEqual([*self.win.project.clips, *self.win.project.audio_clips], objects)
        for a, b in zip([*self.win.project.clips, *self.win.project.audio_clips], objects):
            self.assertIs(a, b)
        self.assertSynced()
        self.history.redo()
        self.assertEqual(self.state(), after)
        self.assertSynced()
        return before, after

    def select(self, *ids):
        self.tl.scene.clearSelection()
        for i in ids:
            self.item(i).setSelected(True)

    def cursor(self, seconds):
        self.tl.cursor_x = seconds * self.tl.pps
        self.tl.refresh_cursor()

    # ------------------------------------------------------------ operaciones

    def test_split_video_and_audio(self):
        self.select("v1")
        self.cursor(2.0)
        self.check(self.win.split_selected_clip)
        self.history.undo()
        self.assertTrue(self.item("v1").isSelected())
        self.select("a1")
        self.cursor(2.5)
        self.check(self.win.split_selected_clip)
        self.tl.scene.clearSelection()
        self.cursor(3.0)
        self.check(self.tl.split_at_cursor)

    def test_delete_and_restore_order_and_selection(self):
        self.select("v1", "a1")
        self.check(self.tl.delete_selected)
        self.history.undo()
        self.assertEqual([c.id for c in self.win.project.clips], ["v1", "v2"])
        self.assertTrue(self.item("v1").isSelected() and self.item("a1").isSelected())

    def test_separate_audio_tracks_and_properties(self):
        clip = self.win.project.clips[0]
        self.check(lambda: self.tl.separate_audio(clip))
        self.check(self.win.add_audio_track)
        self.check(self.win.remove_audio_track)
        self.select("v1")
        self.check(self.win.apply_transition)
        self.check(lambda: self.win.set_project_resolution(1280, 720))

    def test_mouse_move_trim_and_volume(self):
        before, after = self.check(lambda: self.drag(self.at("v2"), 100))
        self.assertAlmostEqual(after["clips"][1]["timeline_start"], 8.0, delta=0.2)
        self.assertEqual(self.history.stack.undoText(), "Mover")
        self.check(lambda: self.drag(self.at("v1", fx=0.99), -50))
        self.assertEqual(self.history.stack.undoText(), "Recortar")
        self.check(lambda: self.drag(self.at("v1", fx=0.01), 40))
        line = self.at("v1", fy=1 - self.win.project.clips[0].volume / 2.0)
        self.check(lambda: self.drag(line, 0, -15))
        self.assertEqual(self.history.stack.undoText(), "Cambiar volumen")

    def test_mouse_audio_move_and_trim(self):
        self.check(lambda: self.drag(self.at("a1", fy=0.2), 150))
        self.check(lambda: self.drag(self.at("a1", fx=0.99, fy=0.2), -40))
        self.check(lambda: self.drag(self.at("a1", fy=0.2), 0, 40))

    def test_mouse_group_and_ripple(self):
        self.select("v1", "v2")
        self.check(lambda: self.drag(self.at("v2"), 100))
        self.history.undo()
        self.tl.scene.clearSelection()
        self.check(lambda: self.drag(self.at("v1"), 60, modifiers=SHIFT))

    def test_click_without_change_is_not_recorded(self):
        QTest.mouseClick(self.tl.viewport(), LEFT, pos=self.at("v1"))
        QTest.mouseClick(self.tl.viewport(), LEFT, pos=self.at("a1", fy=0.2))
        self.assertEqual(self.history.stack.count(), 0)

    def test_magnetic_track_is_not_reapplied_after_undo(self):
        before, _ = self.check(lambda: self.tl.toggle_magnetic(0))
        self.history.undo()
        self.tl.zoom_in()      # fuerza refresh()
        self.assertEqual(self.state(), before)
        self.assertFalse(self.tl.is_magnetic(0))
        self.history.redo()
        self.select("v1")
        self.check(self.tl.delete_selected)

    def test_preview_transform_and_reset_rotation(self):
        preview = self.win.ui.preview
        preview.engine = None     # decodificar la imagen con Qt, sin engine.dll
        self.win.preview_clip_at(0.0)
        self.app.processEvents()
        center = preview.rect().center()
        QTest.mouseClick(preview, LEFT, pos=center)
        self.assertEqual(self.history.stack.count(), 0)
        self.check(lambda: self.drag(center, 60, 30, widget=preview))
        self.assertEqual(self.history.stack.undoText(), "Transformar")
        clip = self.win.project.clips[0]
        with self.history.transaction("Rotar"):
            clip.rotation = 30.0
        preview.current_clip = clip
        self.check(preview._reset_clip_rotation)

    def test_add_and_drop_clip(self):
        with patch.object(self.win, "_get_probe", return_value=(2.0, "")):
            self.check(lambda: self.win.add_to_timeline(self.image))
        mime = QMimeData()
        mime.setText(self.image)
        pos = QPointF(self.tl.mapFromScene(QPointF(20 * self.tl.pps, self.tl.track_y(0) + 10)))
        event = QDropEvent(pos, Qt.DropAction.CopyAction, mime, LEFT,
                           Qt.KeyboardModifier.NoModifier)
        with patch("timeline.timeline.probe_info", return_value=(2.0, "")):
            self.check(lambda: self.tl.dropEvent(event))

    # --------------------------------------------------------------- historial

    def test_sequences_branch_and_composite(self):
        states = [self.state()]
        self.cursor(2.0)
        for operation in (
            self.tl.split_at_cursor,
            lambda: self.drag(self.at("v2"), 100),
            lambda: (self.select("v2"), self.tl.delete_selected()),
            self.win.add_audio_track,
        ):
            operation()
            states.append(self.state())
        for expected in reversed(states[:-1]):
            self.history.undo()
            self.assertEqual(self.state(), expected)
        for expected in states[1:]:
            self.history.redo()
            self.assertEqual(self.state(), expected)
            self.assertSynced()

        self.history.undo()
        self.history.undo()
        with self.history.transaction("Compuesta"):
            self.win.add_audio_track()
            self.win.add_audio_track()
        self.assertFalse(self.history.stack.canRedo())
        self.assertEqual(self.history.stack.count(), 3)
        self.history.undo()
        self.assertEqual(self.state(), states[2])

    def test_keyboard_and_menu(self):
        original = self.state()
        self.win.add_audio_track()
        changed = self.state()
        self.tl.setFocus()
        for redo_keys in ((Qt.Key.Key_Z, CTRL | SHIFT), (Qt.Key.Key_Y, CTRL)):
            QTest.keyClick(self.tl, Qt.Key.Key_Z, CTRL)
            self.assertEqual(self.state(), original)
            QTest.keyClick(self.tl, *redo_keys)
            self.assertEqual(self.state(), changed)

        menu = QMenu()
        undo, redo = self.history.add_menu_actions(menu)
        self.assertTrue(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        undo.trigger()
        self.app.processEvents()
        self.assertEqual(self.state(), original)

    def test_buttons_delete_key_and_context_menu(self):
        buttons = {b.text(): b for b in self.win.findChildren(QPushButton)}
        self.check(buttons["＋ Pista"].click)
        self.check(buttons["－ Pista"].click)
        self.cursor(2.0)
        self.check(buttons["✂  Split"].click)
        self.history.undo()
        self.select("v2")
        self.check(lambda: QTest.keyClick(self.tl, Qt.Key.Key_Delete))
        self.history.undo()

        test = self

        class ChoosingMenu(QMenu):
            def exec(menu, *_a):     # en lugar de abrirse, pulsa "Split"
                texts = [a.text() for a in menu.actions()]
                test.assertTrue(texts[0].startswith("Deshacer"))
                test.assertTrue(texts[1].startswith("Rehacer"))
                next(a for a in menu.actions() if a.text().startswith("Split")).trigger()

        def open_menu():
            pos = self.at("v1")
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos,
                                      self.tl.viewport().mapToGlobal(pos))
            # El menú propio del clip no interesa aquí: forzar el de la timeline.
            with patch("timeline.items.ClipItem.contextMenuEvent",
                       lambda _self, e: e.ignore()), patch("timeline.timeline.QMenu", ChoosingMenu):
                self.tl.contextMenuEvent(event)

        self.cursor(2.0)
        with patch.object(self.tl, "mapToScene", return_value=QPointF(self.tl.cursor_x, 50)):
            self.tl.scene.clearSelection()
            self.check(open_menu)

    def test_load_project_clears_history(self):
        path = os.path.join(self.tmp.name, "other.meproj")
        self.make_project().save(path)
        self.win.add_audio_track()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(path, "")):
            self.win.load_project()
        self.assertEqual(self.history.stack.count(), 0)
        self.assertSynced()


if __name__ == "__main__":
    unittest.main()

"""Snapping magnético con arrastres reales de ratón sobre la timeline."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from project.models import AudioClip, Clip, Project, TextClip
from timeline.timeline import TimelineView

APP = QApplication.instance() or QApplication([])
KINDS = ("video", "imagen", "audio", "texto")


class Case(unittest.TestCase):
    def build(self, *specs):
        """specs: (tipo, id, inicio, duración, pista)."""
        project = Project()
        for kind, item_id, start, duration, track in specs:
            if kind in ("video", "imagen"):
                source = "a.mp4" if kind == "video" else "a.png"
                project.clips.append(Clip(
                    id=item_id, source=source, timeline_start=start,
                    source_in=0.0, source_out=duration, track=track))
            elif kind == "audio":
                project.audio_clips.append(AudioClip(
                    id=item_id, source_clip_id="", source="a.wav", timeline_start=start,
                    source_in=0.0, source_out=duration, track=track))
                project.num_audio_tracks = max(project.num_audio_tracks, track + 1)
            else:
                project.text_clips.append(TextClip(
                    id=item_id, timeline_start=start, duration=duration, track=track))
        view = TimelineView(project, None, lambda *a: None, lambda *a, **k: None)
        view.resize(1900, 800)
        view.show()
        APP.processEvents()
        self.addCleanup(view.close)
        return view

    def item(self, view, item_id):
        for table in (view._items_by_clip_id, view._items_by_audio_id, view._items_by_text_id):
            if item_id in table:
                return table[item_id]
        raise KeyError(item_id)

    def model(self, view, item_id):
        p = view.project
        return next(c for c in [*p.clips, *p.audio_clips, *p.text_clips] if c.id == item_id)

    def send(self, view, kind, point, modifiers=Qt.KeyboardModifier.NoModifier):
        pos = QPointF(view.mapFromScene(point))
        left = Qt.MouseButton.LeftButton
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else left
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else left
        APP.sendEvent(view.viewport(), QMouseEvent(
            kind, pos, view.viewport().mapToGlobal(pos), button, buttons, modifiers))

    def press(self, view, item_id, at=None, modifiers=Qt.KeyboardModifier.NoModifier):
        item = self.item(view, item_id)
        rect = item.rect()
        local = QPointF(round(rect.width() * 0.3) if at is None else at, 2)
        self.grab = item.pos() + local
        self.origin_x = item.pos().x()
        self.send(view, QEvent.Type.MouseButtonPress, self.grab, modifiers)

    def move_to(self, view, x):
        """Mueve el ratón para que el borde izquierdo propuesto sea x."""
        self.send(view, QEvent.Type.MouseMove,
                  QPointF(self.grab.x() + x - self.origin_x, self.grab.y()))

    def release(self, view):
        self.send(view, QEvent.Type.MouseButtonRelease, self.grab)

    def start_of(self, view, item_id):
        return self.model(view, item_id).timeline_start


class PairTests(Case):
    def test_every_pair_both_edges(self):
        for moving in KINDS:
            for target in KINDS:
                for own in (0.0, 1.0):          # inicio / final del que se mueve
                    for other in (0.0, 1.0):    # inicio / final del objetivo
                        with self.subTest(moving=moving, target=target, own=own, other=other):
                            view = self.build((moving, "m", 2.0, 2.0, 0),
                                              (target, "t", 12.0, 3.0, 1))
                            expected = 12.0 + 3.0 * other - 2.0 * own
                            self.press(view, "m")
                            self.move_to(view, expected * view.pps + 5)
                            self.assertTrue(view.snap_line.isVisible())
                            self.assertAlmostEqual(view.snap_line.line().x1(),
                                                   (12.0 + 3.0 * other) * view.pps, places=3)
                            self.release(view)
                            self.assertAlmostEqual(self.start_of(view, "m"), expected, places=6)
                            self.assertFalse(view.snap_line.isVisible())


class BehaviourTests(Case):
    def test_acquire_release_and_free_movement(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                view = self.build((kind, "m", 2.0, 2.0, 0), ("audio", "t", 12.0, 3.0, 1))
                self.press(view, "m")
                for proposed, expected in ((590, 590), (596, 600), (611, 600), (615, 615), (611, 611)):
                    self.move_to(view, proposed)
                    self.assertAlmostEqual(self.item(view, "m").pos().x(), expected, delta=0.01)
                self.assertFalse(view.snap_line.isVisible())
                self.release(view)

    def test_far_from_targets(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0))
        self.press(view, "m")
        self.move_to(view, 333)
        self.assertAlmostEqual(self.item(view, "m").pos().x(), 333, delta=0.01)
        self.assertFalse(view.snap_line.isVisible())
        self.release(view)

    def test_no_stale_target_in_next_drag(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 3.0, 0))
        self.press(view, "m")
        self.move_to(view, 596)
        self.release(view)
        view.project.clips.clear()
        view.refresh()
        self.press(view, "m")
        self.move_to(view, 610)
        self.assertAlmostEqual(self.item(view, "m").pos().x(), 610, delta=0.01)
        self.release(view)

    def test_closer_target_takes_over(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 3.0, 0),
                          ("texto", "u", 12.2, 3.0, 0))
        self.press(view, "m")
        self.move_to(view, 598)
        self.assertAlmostEqual(self.item(view, "m").pos().x(), 600, delta=0.01)
        self.move_to(view, 609)
        self.assertAlmostEqual(self.item(view, "m").pos().x(), 610, delta=0.01)
        self.release(view)

    def test_zoom_keeps_pixel_threshold(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 3.0, 0))
        view.set_zoom(2.0)
        self.press(view, "m")
        self.move_to(view, 12.0 * view.pps - 6)
        self.release(view)
        self.assertAlmostEqual(self.start_of(view, "m"), 12.0, places=6)

    def test_short_clip_uses_real_duration(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 0.2, 0))
        self.press(view, "m")
        self.move_to(view, 12.2 * view.pps + 2)
        self.release(view)
        self.assertAlmostEqual(self.start_of(view, "m"), 12.2, places=6)

    def test_video_center_still_snaps(self):
        view = self.build(("video", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 4.0, 1))
        self.press(view, "m")
        self.move_to(view, 14.0 * view.pps + 4)
        self.release(view)
        self.assertAlmostEqual(self.start_of(view, "m"), 14.0, places=6)


class RestrictionTests(Case):
    def test_no_overlap_in_same_track(self):
        for kind in ("video", "audio", "texto"):
            with self.subTest(kind=kind):
                view = self.build((kind, "m", 1.0, 2.0, 0), (kind, "t", 10.0, 3.0, 0),
                                  ("audio" if kind != "audio" else "video", "x", 8.1, 1.0, 1))
                self.press(view, "m")
                self.move_to(view, 8.1 * view.pps + 3)   # invadiría "t"
                self.release(view)
                self.assertLessEqual(self.start_of(view, "m") + 2.0, 10.0 + 1e-6)

    def test_group_keeps_spacing(self):
        view = self.build(("video", "m", 1.0, 2.0, 0), ("video", "n", 4.0, 2.0, 0),
                          ("audio", "t", 12.0, 3.0, 0))
        for item_id in ("m", "n"):
            self.item(view, item_id).setSelected(True)
        self.press(view, "m")
        self.move_to(view, 12.0 * view.pps - 5)
        self.release(view)
        self.assertAlmostEqual(self.start_of(view, "m"), 12.0, places=6)
        self.assertAlmostEqual(self.start_of(view, "n"), 15.0, places=6)

    def test_selected_items_move_together_and_are_not_targets(self):
        for lead, follower in (("audio", "audio"), ("video", "audio")):
            with self.subTest(lead=lead, follower=follower):
                view = self.build((lead, "m", 1.0, 2.0, 0), (follower, "n", 3.05, 2.0, 1),
                                  ("texto", "t", 12.0, 3.0, 0))
                for item_id in ("m", "n"):
                    self.item(view, item_id).setSelected(True)
                self.press(view, "m")
                self.move_to(view, 7.0 * view.pps)        # "n" no debe atraer a "m"
                self.assertAlmostEqual(self.item(view, "m").pos().x(), 350, delta=0.01)
                self.move_to(view, 12.0 * view.pps - 5)
                self.release(view)
                self.assertAlmostEqual(self.start_of(view, "m"), 12.0, places=6)
                self.assertAlmostEqual(self.start_of(view, "n"), 14.05, places=6)

    def test_ripple(self):
        view = self.build(("video", "m", 2.0, 2.0, 0), ("video", "n", 4.0, 2.0, 0),
                          ("audio", "t", 12.0, 3.0, 0))
        self.press(view, "m", modifiers=Qt.KeyboardModifier.ShiftModifier)
        self.move_to(view, 12.0 * view.pps - 5)
        self.release(view)
        self.assertAlmostEqual(self.start_of(view, "m"), 12.0, places=6)
        self.assertAlmostEqual(self.start_of(view, "n"), 14.0, places=6)

    def test_trim_does_not_snap(self):
        for kind in ("video", "audio"):
            with self.subTest(kind=kind):
                view = self.build((kind, "m", 2.0, 4.0, 0), ("texto", "t", 5.0, 3.0, 0))
                width = self.item(view, "m").rect().width()
                self.press(view, "m", at=width - 2)
                self.send(view, QEvent.Type.MouseMove,
                          QPointF(self.grab.x() - 45, self.grab.y()))
                self.release(view)
                self.assertAlmostEqual(self.model(view, "m").duration, 3.1, delta=0.03)

    def test_text_trim_snaps_to_audio(self):
        view = self.build(("texto", "m", 2.0, 4.0, 0), ("audio", "t", 7.0, 3.0, 0))
        width = self.item(view, "m").rect().width()
        self.press(view, "m", at=width - 2)
        self.send(view, QEvent.Type.MouseMove, QPointF(self.grab.x() + 46, self.grab.y()))
        self.release(view)
        self.assertAlmostEqual(self.model(view, "m").duration, 5.0, places=6)

    def test_undo_restores_drag(self):
        view = self.build(("audio", "m", 2.0, 2.0, 0), ("video", "t", 12.0, 3.0, 0))
        self.press(view, "m")
        self.move_to(view, 596)
        self.release(view)
        view.history.stack.undo()
        self.assertAlmostEqual(self.start_of(view, "m"), 2.0, places=6)


if __name__ == "__main__":
    unittest.main()

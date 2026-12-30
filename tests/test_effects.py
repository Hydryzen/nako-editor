import json
import os
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QStackedWidget

from effects import registry, stack
from effects.preview import EffectCache, process_qimage
from project.models import Clip, Project
from runtime_paths import ffmpeg_path, ffprobe_path

APP = QApplication.instance() or QApplication([])


def make_clip(**extra):
    return Clip(id="clip-1", source="video.mp4", timeline_start=0.0,
                source_in=0.0, source_out=2.0, **extra)


def with_values(effect_id, **values):
    instance = stack.new_instance(effect_id)
    instance["params"].update(values)
    return instance


def pattern(width=160, height=96):
    """Degradados y un bloque nítido; alfa parcial en la mitad derecha."""
    x = np.linspace(0, 255, width)[None, :].repeat(height, 0)
    y = np.linspace(0, 255, height)[:, None].repeat(width, 1)
    rgba = np.dstack([x, y, 255 - x, np.full_like(x, 255)]).astype(np.uint8)
    rgba[30:60, 50:100, :3] = (200, 40, 90)
    rgba[:, width // 2:, 3] = 180
    return rgba


def run_ffmpeg(rgba, effects):
    height, width = rgba.shape[:2]
    chain = ",".join(["format=rgba"] + stack.ffmpeg_filters(effects, "t") + ["format=rgba"])
    result = subprocess.run(
        [ffmpeg_path(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
         "-s", f"{width}x{height}", "-i", "pipe:0", "-filter_complex", chain,
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"],
        input=rgba.tobytes(), capture_output=True, timeout=60,
    )
    if result.returncode:
        raise AssertionError(result.stderr.decode("utf-8", "replace"))
    return np.frombuffer(result.stdout, np.uint8).reshape(height, width, 4)


class CoreTests(unittest.TestCase):
    def test_neutral_values_do_nothing(self):
        for definition in registry.all_effects():
            neutral = {"blur": {"value": 0}, "vignette": {"value": 0}, "grayscale": {"value": 0},
                       "zoom": {"value": 100},
                       "chromatic_aberration": {"value": 0}, "crop": dict(left=0, top=0, right=0, bottom=0)}
            if definition.category == registry.FILTER_CATEGORY:
                instance = with_values(definition.id, intensity=0)
            else:
                instance = with_values(definition.id, **neutral.get(definition.id, {}))
            self.assertEqual(stack.active_ops([instance]), [], definition.id)
            self.assertEqual(stack.ffmpeg_filters([instance], "t"), [])
        rgba = pattern()
        self.assertIs(stack.apply_ops(rgba, []), rgba)
        out = stack.apply_ops(rgba, stack.active_ops([with_values("brightness", value=10)]))
        np.testing.assert_array_equal(out[:, :, 3], rgba[:, :, 3])

    def test_multiple_effects_order_toggle_reset_remove(self):
        clip = make_clip()
        bright = stack.add_effect(clip, "brightness")
        contrast = stack.add_effect(clip, "contrast")
        stack.set_param(clip, bright["id"], "value", 40)
        stack.set_param(clip, contrast["id"], "value", 60)
        first = stack.apply_ops(pattern(), stack.active_ops(clip.effects))
        stack.move_effect(clip, contrast["id"], -1)
        second = stack.apply_ops(pattern(), stack.active_ops(clip.effects))
        self.assertFalse(np.array_equal(first, second))
        np.testing.assert_array_equal(first[:, :, 3], pattern()[:, :, 3])

        stack.set_enabled(clip, bright["id"], False)
        self.assertEqual(len(stack.active_ops(clip.effects)), 1)
        stack.reset_effect(clip, contrast["id"])
        self.assertEqual(stack.active_ops(clip.effects), [])
        stack.remove_effect(clip, bright["id"])
        self.assertEqual([e["type"] for e in clip.effects], ["contrast"])

    def test_filter_replaces_filter_and_no_duplicates(self):
        clip = make_clip()
        stack.add_effect(clip, "brightness")
        stack.add_effect(clip, "sepia")
        stack.add_effect(clip, "brightness")
        stack.add_effect(clip, "cool")
        self.assertEqual([e["type"] for e in clip.effects], ["brightness", "cool"])

    def test_invalid_values_are_safe(self):
        self.assertEqual(stack.param_values(with_values("brightness", value=9999))["value"], 100)
        self.assertEqual(stack.param_values(with_values("gamma", value="x"))["value"], 100)

    def test_save_load_uuid_unknown_and_old_projects(self):
        unknown = {"id": "u1", "type": "del_futuro", "enabled": True, "params": {"a": 1}}
        clip = make_clip(effects=[with_values("saturation", value=30), unknown])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.meproj")
            Project(clips=[clip]).save(path)
            loaded = Project.load(path).clips[0]
            self.assertEqual(loaded.id, "clip-1")
            self.assertEqual(loaded.effects, clip.effects)
            self.assertEqual(len(stack.active_ops(loaded.effects)), 1)

            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            del data["clips"][0]["effects"]                 # proyecto antiguo
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            self.assertEqual(Project.load(path).clips[0].effects, [])

    def test_preview_cache(self):
        from PySide6.QtGui import QImage
        rgba = pattern()
        image = QImage(rgba.data, 160, 96, 640, QImage.Format.Format_RGBA8888).copy()
        cache = EffectCache()
        effects = [with_values("brightness", value=20)]
        first = cache.apply("k", image, effects, (160, 96))
        self.assertIs(cache.apply("k", image, effects, (160, 96)), first)
        effects = [with_values("brightness", value=30)]
        self.assertIsNot(cache.apply("k", image, effects, (160, 96)), first)
        self.assertIs(cache.apply("k", image, [], (160, 96)), image)


class TimelineTests(unittest.TestCase):
    def setUp(self):
        from media.media import PreviewWidget
        from timeline.timeline import TimelineView
        from ui.effects_panel import install_effects_panel

        self.project = Project(clips=[make_clip()])
        preview = PreviewWidget(get_resolution=lambda: self.project.resolution)
        timeline = TimelineView(self.project, preview, lambda *_: None, lambda *_a, **_k: None)
        ui = type("UI", (), {"preview": preview, "stack": QStackedWidget()})()
        window = type("Window", (), {})()
        window.timeline, window.ui, window.history = timeline, ui, timeline.history
        window.project = self.project
        self.timeline, self.window = timeline, window
        self.panel = install_effects_panel(window)
        self.clip = self.project.clips[0]
        timeline._items_by_clip_id[self.clip.id].setSelected(True)

    def test_panel_edits_model_with_undo_redo(self):
        history = self.timeline.history
        self.panel.apply_effect("brightness")
        properties = self.window.properties_panel
        (effect_id, card), = properties.cards.items()
        slider = card["controls"]["value"][0]
        slider.sliderPressed.emit()
        for value in (10, 25, 50):
            slider.setValue(value)
        slider.sliderReleased.emit()
        self.assertEqual(self.clip.effects[0]["params"]["value"], 50)
        history.undo()                                      # el arrastre entero
        self.assertEqual(self.clip.effects[0]["params"]["value"], 0)
        history.undo()
        self.assertEqual(self.clip.effects, [])
        history.redo()
        history.redo()
        self.assertEqual(self.clip.effects[0]["params"]["value"], 50)

        self.timeline._items_by_clip_id[self.clip.id].setSelected(True)
        properties.refresh()
        count = history.stack.count()
        properties.cards[effect_id]["enabled"].setChecked(False)
        self.assertFalse(self.clip.effects[0]["enabled"])
        self.assertEqual(history.stack.count(), count + 1)
        properties.cards[effect_id]["remove"].click()
        self.assertEqual(self.clip.effects, [])
        history.undo()
        self.assertEqual(len(self.clip.effects), 1)

    def test_original_card_removes_only_filters(self):
        self.panel.apply_effect("brightness")
        self.panel.apply_effect("sepia")
        self.panel.apply_effect("original")
        self.assertEqual([e["type"] for e in self.clip.effects], ["brightness"])

    def test_transform_edits_clip_fields_with_undo(self):
        self.window.properties_panel._media_sizes[self.clip.source] = (1280, 720)
        history = self.timeline.history
        self.window.properties_panel.set_transform("scale", 50)
        self.assertAlmostEqual(self.clip.width, 960)
        self.assertAlmostEqual(self.clip.height, 540)
        self.window.properties_panel.set_transform("opacity", 40)
        self.window.properties_panel.set_transform("x", 100)
        self.assertEqual((self.clip.opacity, self.clip.x), (0.4, 100.0))
        history.undo()
        self.assertEqual(self.clip.x, 0.0)
        self.window.properties_panel.reset_transform()
        self.assertEqual((self.clip.width, self.clip.opacity), (None, 1.0))
        history.undo()
        self.assertAlmostEqual(self.clip.width, 960)

    def test_crop_disables_covering_in_transitions(self):
        from transitions.timing import _incoming_covers
        other = make_clip()
        self.assertTrue(_incoming_covers(self.clip, other, (640, 360), None))
        stack.add_effect(other, "crop")
        self.assertFalse(_incoming_covers(self.clip, other, (640, 360), None))

    def test_split_does_not_share_effects(self):
        stack.add_effect(self.clip, "sepia")
        right = self.timeline.editing.split_clip(self.clip, 1.0)
        right.effects[0]["params"]["intensity"] = 10
        self.assertEqual(self.clip.effects[0]["params"]["intensity"], 100)


@unittest.skipUnless(ffmpeg_path(), "sin FFmpeg")
class ExportTests(unittest.TestCase):
    def test_preview_matches_ffmpeg(self):
        cases = {
            "lut": ([with_values("brightness", value=25), with_values("contrast", value=40),
                     with_values("gamma", value=160), with_values("temperature", value=-60)], 0),
            "matrix": ([with_values("saturation", value=170), with_values("hue", value=75)], 3),
            "sharpness": ([with_values("sharpness", value=80)], 6),
        }
        for definition in registry.all_effects():
            if definition.category == registry.FILTER_CATEGORY:
                cases[definition.id] = ([stack.new_instance(definition.id)], 6)
        # (efecto, error medio máximo): FFmpeg y OpenCV redondean o interpolan distinto.
        spatial = {
            "blur": (with_values("blur", value=20), 3.0),
            "vignette": (with_values("vignette", value=60), 1.0),
            "grayscale": (with_values("grayscale"), 1.0),
            "zoom": (with_values("zoom", value=150), 5.0),
            "crop": (with_values("crop", left=10, top=20, right=5, bottom=0), 0.01),
        }
        rgba = pattern()
        for name, (effect, limit) in spatial.items():
            with self.subTest(name):
                expected = stack.apply_ops(rgba, stack.active_ops([effect])).astype(int)
                error = np.abs(expected - run_ffmpeg(rgba, [effect]).astype(int))
                print(f"\n  {name}: error medio {error[:, :, :3].mean():.2f}", end="")
                self.assertLessEqual(error[:, :, :3].mean(), limit)
                self.assertLessEqual(error[:, :, 3].mean(), 1.0)
        for name, (effects, limit) in cases.items():
            expected = stack.apply_ops(rgba, stack.active_ops(effects)).astype(int)
            actual = run_ffmpeg(rgba, effects).astype(int)
            error = np.abs(expected - actual)
            with self.subTest(name):
                # La nitidez pasa por YUV en FFmpeg: se compara el error medio.
                measure = error[:, :, :3].mean() if name == "sharpness" else error[:, :, :3].max()
                self.assertLessEqual(measure, limit)
                self.assertLessEqual(error[:, :, 3].max(), 1)

    def test_export_mp4_with_all_effects(self):
        encoders = subprocess.run([ffmpeg_path(), "-hide_banner", "-encoders"],
                                  capture_output=True, text=True).stdout
        if "libopenh264" not in encoders or not ffprobe_path():
            self.skipTest("este FFmpeg no tiene libopenh264/ffprobe")
        from export.exporter import export_project
        effects = []
        for definition in registry.all_effects():
            if definition.category == "Ajustes":
                p = definition.params[0]
                effects.append(with_values(definition.id, value=p.default + 10))
        for key in ("vintage", "blur", "vignette", "grayscale", "zoom", "crop"):
            effects.append(stack.new_instance(key))
        with tempfile.TemporaryDirectory() as folder:
            source, output = os.path.join(folder, "in.mp4"), os.path.join(folder, "out.mp4")
            subprocess.run([ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi",
                            "-i", "testsrc2=s=640x360:r=30:d=2", "-c:v", "libopenh264", source],
                           check=True, timeout=60)
            clips = [make_clip(effects=effects, rotation=10, opacity=0.8),
                     make_clip(effects=effects)]
            clips[0].source = clips[1].source = source
            clips[1].id, clips[1].timeline_start = "clip-2", 2.0
            export_project(Project(resolution=(640, 360), clips=clips), output)
            info = subprocess.run([ffprobe_path(), "-v", "error", "-show_entries", "format=duration",
                                   "-of", "csv=p=0", output], capture_output=True, text=True, check=True)
            self.assertAlmostEqual(float(info.stdout), 4.0, delta=0.15)


class PerformanceTests(unittest.TestCase):
    def test_report_1080p_cost(self):
        from PySide6.QtGui import QImage
        image = QImage(1920, 1080, QImage.Format.Format_RGBA8888)
        image.fill(0xFF336699)
        ops = stack.active_ops([with_values("brightness", value=10), with_values("saturation", value=120),
                                with_values("sharpness", value=30)])
        start = time.perf_counter()
        for _ in range(5):
            process_qimage(image, ops)
        print(f"\n  3 efectos a 1080p: {(time.perf_counter() - start) * 200:.1f} ms por fotograma")


if __name__ == "__main__":
    unittest.main()

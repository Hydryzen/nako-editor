import json
import os
import tempfile
import unittest

from project.history import History, State, restore_model, snapshot_model
from project.models import Project, TextClip


class TestTextModel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "p.meproj")

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_conserva_uuid_y_propiedades(self):
        clip = TextClip.new(2.0, text="Hola\nmundo: 100% 'ñ'", color="#FF0000", x=10.0, font_size=90.0)
        Project(text_clips=[clip]).save(self.path)
        self.assertEqual(Project.load(self.path).text_clips, [clip])

    def test_proyecto_antiguo_sin_textos(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"clips": []}, f)
        self.assertEqual(Project.load(self.path).text_clips, [])

    def test_entradas_invalidas(self):
        items = [
            {"id": "a", "timeline_start": 0, "duration": 0},
            {"id": "b", "timeline_start": "x"},
            {"timeline_start": 0},
            None,
            {"id": "ok", "timeline_start": -1, "color": "rojo", "futuro": 1},
        ]
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"text_clips": items}, f)
        loaded = Project.load(self.path).text_clips
        self.assertEqual([c.id for c in loaded], ["ok"])
        self.assertEqual((loaded[0].timeline_start, loaded[0].color), (0.0, "#FFFFFF"))

    def test_visibilidad_semiabierta(self):
        clip = TextClip.new(2.0)
        self.assertEqual(clip.duration, 5.0)
        self.assertEqual(
            [clip.is_visible_at(t) for t in (1.999, 2.0, 6.999, 7.0)],
            [False, True, True, False],
        )

    def test_historial_global(self):
        project = Project()
        history = History(
            lambda: State(snapshot_model(project), {}, frozenset()),
            lambda state: restore_model(project, state.model),
        )
        clip = TextClip.new(0.0)
        with history.transaction("Agregar texto"):
            project.text_clips.append(clip)
        with history.transaction("Cambiar color"):
            clip.color = "#00FF00"
        history.undo()
        self.assertEqual(clip.color, "#FFFFFF")
        history.undo()
        self.assertEqual(project.text_clips, [])
        history.redo()
        history.redo()
        self.assertIs(project.text_clips[0], clip)
        self.assertEqual(clip.color, "#00FF00")


if __name__ == "__main__":
    unittest.main()

"""La orden de exportación no debe crecer con el grafo de filtros."""
import subprocess
import unittest
from unittest import mock

import export.exporter as exporter
from project.models import Clip, Project

WINDOWS_LIMIT = 32767


class ExportCommandTests(unittest.TestCase):
    def export(self, clips):
        sent = {}

        def fake_run(cmd, **_kwargs):
            sent["length"] = len(subprocess.list2cmdline(cmd))
            sent["from_file"] = "-/filter_complex" in cmd
            if sent["from_file"]:
                with open(cmd[cmd.index("-/filter_complex") + 1], encoding="utf-8") as f:
                    sent["graph"] = f.read()
            else:
                sent["graph"] = cmd[cmd.index("-filter_complex") + 1]
            return subprocess.CompletedProcess(cmd, 0, "", "")

        project = Project(clips=[
            Clip(str(i), rf"C:\Users\user\Videos\proyecto final\toma_{i:03}.mp4", i * 5.0, 0.0, 5.0)
            for i in range(clips)
        ])
        with mock.patch.object(exporter, "ffmpeg_path", return_value="ffmpeg"), \
             mock.patch.object(exporter, "_probe_media_meta", return_value=(True, 10.0)), \
             mock.patch.object(exporter, "_probe_size", return_value=(1920, 1080)), \
             mock.patch.object(exporter.subprocess, "run", fake_run):
            exporter.export_project(project, "salida.mp4")
        return sent

    def test_short_project_keeps_inline_filter(self):
        sent = self.export(3)
        self.assertFalse(sent["from_file"])
        self.assertIn("[aout]", sent["graph"])

    def test_many_clips_fit_in_windows_command_line(self):
        sent = self.export(150)
        self.assertTrue(sent["from_file"])
        self.assertLess(sent["length"], WINDOWS_LIMIT)
        self.assertIn("[v149]", sent["graph"])
        self.assertIn("[aout]", sent["graph"])


if __name__ == "__main__":
    unittest.main()

import os
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
)

def resource_path(*parts):
    return str(BASE_DIR.joinpath(*parts))

def ffmpeg_path():
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffmpeg")

def ffprobe_path():
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffprobe.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffprobe")

import shutil
import sys
from pathlib import Path

import platform_support

BASE_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
)

def resource_path(*parts):
    return str(BASE_DIR.joinpath(*parts))

def ffmpeg_path():
    own = platform_support.tool_path("ffmpeg")
    if own:
        return own
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffmpeg")

def ffprobe_path():
    own = platform_support.tool_path("ffprobe")
    if own:
        return own
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffprobe.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffprobe")

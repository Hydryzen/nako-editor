import shutil
import sys
from pathlib import Path

import platform_support

BASE_DIR = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
)

def resource_path(*parts):
    return str(BASE_DIR.joinpath(*parts))

def _android_tool(name):
    return str(Path(platform_support.native_lib_dir()) / f"lib{name}_exec.so")

def ffmpeg_path():
    if platform_support.IS_ANDROID:
        return _android_tool("ffmpeg")
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffmpeg")

def ffprobe_path():
    if platform_support.IS_ANDROID:
        return _android_tool("ffprobe")
    bundled = BASE_DIR / "engine" / "deps" / "ffmpeg" / "bin" / "ffprobe.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffprobe")


from pathlib import Path

ROOT = Path(SPECPATH)

binaries = []
datas = []

# Motor nativo y sus dependencias.
for f in (ROOT / "engine" / "out").glob("*.dll"):
    binaries.append((str(f), "engine/out"))

# FFmpeg ejecutable y bibliotecas.
ffbin = ROOT / "engine" / "deps" / "ffmpeg" / "bin"
for name in ("ffmpeg.exe", "ffprobe.exe"):
    f = ffbin / name
    binaries.append((str(f), "engine/deps/ffmpeg/bin"))

for f in ffbin.glob("*.dll"):
    binaries.append((str(f), "engine/deps/ffmpeg/bin"))

license_file = ffbin / "LICENSE.txt"
if license_file.exists():
    datas.append((str(license_file), "engine/deps/ffmpeg/bin"))

# Hojas de estilo: conservar las rutas relativas.
for relative in (
    "media/media.qss",
    "timeline/timeline.qss",
    "ui/media_card.qss",
    "ui/styles.qss",
    "ui/transitions_panel.qss",
):
    f = ROOT / relative
    datas.append((str(f), str(Path(relative).parent).replace("\\\\", "/")))

a = Analysis(
    [str(ROOT / "editor.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "cv2",
        "numpy",
        "shiboken6",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "debugger",
        "engine.native_audio",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="NakoEditor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

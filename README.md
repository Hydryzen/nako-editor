# Nako Editor

Nako Editor is an experimental video editor built with Python and C++.

## Features

- Timeline-based video editing.
- Media and clip management.
- Audio playback engine.
- Video playback and preview.
- Basic transitions and video export.

The project is under active development. Features and internal architecture may change.

## Requirements

- Windows
- Python
- PySide6
- CMake 3.20 or later
- C++20-compatible compiler
- FFmpeg development libraries

## Project Structure

```text
nako-editor/
├── editor.py
├── engine/
│   ├── include/
│   ├── libraries/
│   ├── src/
│   └── CMakeLists.txt
├── export/
├── media/
├── playback/
├── project/
├── timeline/
├── transitions/
└── ui/
```

## Building

The C++ engine is built separately using CMake and requires an FFmpeg development installation.

See `engine/CMakeLists.txt` and `engine/fetch-ffmpeg.ps1` for build configuration and dependency setup.

## Third-Party Libraries

This project includes third-party libraries:

- [miniaudio](https://github.com/mackron/miniaudio) — Public Domain or MIT-0.
- [stb_image](https://github.com/nothings/stb) — Public Domain or MIT.

Their original license notices are preserved in their respective source files.

FFmpeg and other external dependencies are subject to their own licenses and terms.

## License

No general license is currently specified for Nako Editor.

Third-party components retain their respective licenses. See their source files for the full license texts.

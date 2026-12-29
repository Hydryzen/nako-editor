# Nako Editor

Nako Editor is an experimental video editor built with Python and C++.
<img width="959" height="475" alt="nako" src="https://github.com/user-attachments/assets/c87ae927-6001-43df-9399-01db5bbd610f" />

## Features

- Multi-track video and audio editing.
- Timeline-based clip management.
- Native audio playback engine.
- Video playback and preview.
- Audio waveform visualization.
- Basic transitions.
- FFmpeg-based MP4 export.
  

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

This project is licensed under the MIT License.
Third-party components retain their respective licenses.

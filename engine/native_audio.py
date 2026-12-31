
import ctypes
import os
from pathlib import Path

from platform_support import engine_library


class NakoSource(ctypes.Structure):
    _fields_ = [
        ("path", ctypes.c_char_p),
        ("timeline_start_us", ctypes.c_int64),
        ("source_in_us", ctypes.c_int64),
        ("source_out_us", ctypes.c_int64),
        ("volume", ctypes.c_float),
        ("muted", ctypes.c_int32),
    ]


class NakoClip(ctypes.Structure):
    _fields_ = [
        ("path", ctypes.c_char_p),
        ("timeline_start_us", ctypes.c_int64),
        ("source_in_us", ctypes.c_int64),
        ("source_out_us", ctypes.c_int64),
        ("flags", ctypes.c_int32),
        ("track", ctypes.c_int32),
        ("volume", ctypes.c_float),
        ("muted", ctypes.c_int32),
        ("opacity", ctypes.c_float),
    ]


class NakoVideoInfo(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("stride", ctypes.c_int32),
        ("ready", ctypes.c_int32),
        ("position_us", ctypes.c_int64),
        ("serial", ctypes.c_uint64),
    ]


class NakoMediaInfo(ctypes.Structure):
    _fields_ = [
        ("duration_us", ctypes.c_int64),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("fps", ctypes.c_double),
        ("has_video", ctypes.c_int32),
        ("has_audio", ctypes.c_int32),
        ("sample_rate", ctypes.c_int32),
        ("channels", ctypes.c_int32),
    ]


CLIP_AUDIO = 1
CLIP_VIDEO = 2


class NakoAudioPlayer:
    STOPPED = 0
    PLAYING = 1
    PAUSED = 2
    ENDED = 3

    def __init__(self, dll_path=None):
        engine_dir = Path(__file__).resolve().parent / "out"

        if dll_path is None:
            dll_path = engine_library(str(engine_dir / "engine.dll"))

        dll_path = Path(dll_path).resolve()

        if not dll_path.is_file():
            raise FileNotFoundError(
                f"No se encontró el motor nativo: {dll_path}"
            )

        # Windows: permite localizar las DLL dependientes de FFmpeg.
        if hasattr(os, "add_dll_directory"):
            self._dll_directory = os.add_dll_directory(
                str(dll_path.parent)
            )

        self._dll = ctypes.CDLL(str(dll_path))
        self._configure_api()
        self._frame_size = (1280, 720)
        self._frame = None
        self._serial = 0
        self._clip_buffer = None
        self._clip_serials = {}

        self._player = self._dll.nako_player_create()

        if not self._player:
            raise RuntimeError(
                "No se pudo crear NakoPlayer."
            )

    def _configure_api(self):
        lib = self._dll

        lib.nako_player_create.argtypes = []
        lib.nako_player_create.restype = ctypes.c_void_p

        lib.nako_player_destroy.argtypes = [ctypes.c_void_p]
        lib.nako_player_destroy.restype = None

        lib.nako_player_set_timeline.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(NakoSource),
            ctypes.c_int32,
        ]
        lib.nako_player_set_timeline.restype = ctypes.c_int

        for name in (
            "nako_player_play",
            "nako_player_pause",
            "nako_player_resume",
            "nako_player_stop",
        ):
            fn = getattr(lib, name)
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int

        lib.nako_player_seek.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int64,
        ]
        lib.nako_player_seek.restype = ctypes.c_int

        lib.nako_player_set_volume.argtypes = [
            ctypes.c_void_p,
            ctypes.c_float,
        ]
        lib.nako_player_set_volume.restype = ctypes.c_int

        lib.nako_player_set_muted.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int32,
        ]
        lib.nako_player_set_muted.restype = ctypes.c_int

        lib.nako_player_get_position_us.argtypes = [
            ctypes.c_void_p
        ]
        lib.nako_player_get_position_us.restype = ctypes.c_int64

        lib.nako_player_get_state.argtypes = [
            ctypes.c_void_p
        ]
        lib.nako_player_get_state.restype = ctypes.c_int32

        lib.nako_player_get_duration_us.argtypes = [
            ctypes.c_void_p
        ]
        lib.nako_player_get_duration_us.restype = ctypes.c_int64

        lib.nako_player_pop_error.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.c_char_p,
            ctypes.c_int32,
        ]
        lib.nako_player_pop_error.restype = ctypes.c_int

        lib.nako_player_clear_errors.argtypes = [
            ctypes.c_void_p
        ]
        lib.nako_player_clear_errors.restype = None

        lib.nako_player_set_clips.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(NakoClip), ctypes.c_int32,
        ]
        lib.nako_player_set_video_output.argtypes = [
            ctypes.c_void_p, ctypes.c_int32, ctypes.c_int32,
            ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8,
        ]
        lib.nako_player_get_video_frame.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64,
            ctypes.POINTER(NakoVideoInfo),
        ]
        lib.nako_player_set_source_gain.argtypes = [
            ctypes.c_void_p, ctypes.c_int32, ctypes.c_float, ctypes.c_int32,
        ]
        lib.nako_player_set_min_duration_us.argtypes = [
            ctypes.c_void_p, ctypes.c_int64,
        ]
        lib.nako_player_get_clip_frame.argtypes = [
            ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p, ctypes.c_int64,
            ctypes.POINTER(NakoVideoInfo),
        ]
        lib.nako_player_get_clip_frame.restype = ctypes.c_int
        lib.nako_probe.argtypes = [
            ctypes.c_char_p, ctypes.POINTER(NakoMediaInfo),
        ]
        for name in (
            "nako_player_set_clips",
            "nako_player_set_video_output",
            "nako_player_get_video_frame",
            "nako_player_set_source_gain",
            "nako_player_set_min_duration_us",
            "nako_probe",
        ):
            getattr(lib, name).restype = ctypes.c_int

    def set_clips(self, clips):
        """
        clips: diccionarios con path, start, source_in, source_out (segundos),
        audio, video (bool), track, volume, muted, opacity.
        """
        paths = []
        native = (NakoClip * len(clips))()

        for i, clip in enumerate(clips):
            paths.append(os.fsencode(os.fspath(clip["path"])))
            flags = (
                (CLIP_AUDIO if clip.get("audio") else 0)
                | (CLIP_VIDEO if clip.get("video") else 0)
            )
            native[i] = NakoClip(
                paths[-1],
                self._to_us(clip.get("start", 0)),
                self._to_us(clip.get("source_in", 0)),
                self._to_us(clip.get("source_out", 0)),
                flags,
                int(clip.get("track", 0)),
                float(clip.get("volume", 1.0)),
                int(bool(clip.get("muted", False))),
                float(clip.get("opacity", 1.0)),
            )

        self._check(
            self._dll.nako_player_set_clips(self._player, native, len(clips)),
            "set_clips",
        )
        self._clip_serials = {}

    def set_video_output(self, width, height, background=(0, 0, 0)):
        self._check(
            self._dll.nako_player_set_video_output(
                self._player, int(width), int(height), *background
            ),
            "set_video_output",
        )
        self._frame_size = (int(width), int(height))
        self._frame = None
        self._clip_buffer = None
        self._clip_serials = {}

    def video_frame(self):
        """
        Devuelve (buffer RGBA, width, height, stride) si hay imagen nueva;
        None si no cambió o aún no está lista. El buffer se reutiliza.
        """
        width, height = self._frame_size

        if self._frame is None:
            self._frame = (ctypes.c_uint8 * (width * height * 4))()
            self._serial = 0

        info = NakoVideoInfo(serial=self._serial)
        # Se compone en el buffer solo cuando cambia el contenido.
        result = self._dll.nako_player_get_video_frame(
            self._player, self._frame, len(self._frame), ctypes.byref(info)
        )

        if result < 0:
            raise RuntimeError(f"NakoPlayer video_frame falló: código {result}")

        self._serial = info.serial

        if result != 0 or not info.ready:
            if not info.ready:
                self._serial = 0
            return None

        return self._frame, info.width, info.height, info.stride

    def clip_frame(self, index, force=False):
        """
        (buffer RGBA, width, height) del clip si hay imagen nueva; None si no.
        El buffer se reutiliza: copiarlo antes de la siguiente llamada.
        """
        width, height = self._frame_size

        if self._clip_buffer is None:
            self._clip_buffer = (ctypes.c_uint8 * (width * height * 4))()

        info = NakoVideoInfo(serial=0 if force else self._clip_serials.get(index, 0))
        result = self._dll.nako_player_get_clip_frame(
            self._player, int(index), self._clip_buffer,
            len(self._clip_buffer), ctypes.byref(info),
        )

        if result != 0:  # sin cambios, aún sin imagen o inactivo
            return None

        self._clip_serials[index] = info.serial
        return self._clip_buffer, info.width, info.height

    def set_source_gain(self, index, volume, muted=False):
        self._check(
            self._dll.nako_player_set_source_gain(
                self._player, int(index), float(volume), int(bool(muted))
            ),
            "set_source_gain",
        )

    def set_min_duration(self, seconds):
        self._check(
            self._dll.nako_player_set_min_duration_us(
                self._player, self._to_us(seconds)
            ),
            "set_min_duration",
        )

    def probe(self, path):
        info = NakoMediaInfo()
        self._check(
            self._dll.nako_probe(os.fsencode(os.fspath(path)), ctypes.byref(info)),
            "probe",
        )
        return {name: getattr(info, name) for name, _ in info._fields_}

    @staticmethod
    def _to_us(seconds):
        return round(float(seconds) * 1_000_000)

    def set_timeline(self, sources):
        """
        sources:
            (path, timeline_start, source_in, source_out, volume, muted)
        """
        encoded_paths = []
        native_sources = []

        for path, start, source_in, source_out, volume, muted in sources:
            encoded_paths.append(
                os.fsencode(os.fspath(path))
            )

            native_sources.append(
                NakoSource(
                    path=encoded_paths[-1],
                    timeline_start_us=self._to_us(start),
                    source_in_us=self._to_us(source_in),
                    source_out_us=self._to_us(source_out),
                    volume=float(volume),
                    muted=int(bool(muted)),
                )
            )

        if native_sources:
            array_type = NakoSource * len(native_sources)
            array = array_type(*native_sources)
            pointer = array
        else:
            array = None
            pointer = None

        result = self._dll.nako_player_set_timeline(
            self._player,
            pointer,
            len(native_sources),
        )

        self._check(result, "set_timeline")

        # El motor copia las fuentes durante la llamada.
        return len(native_sources)

    def play(self):
        self._check(
            self._dll.nako_player_play(self._player), "play"
        )

    def pause(self):
        self._check(
            self._dll.nako_player_pause(self._player), "pause"
        )

    def resume(self):
        self._check(
            self._dll.nako_player_resume(self._player), "resume"
        )

    def stop(self):
        self._check(
            self._dll.nako_player_stop(self._player), "stop"
        )

    def seek(self, seconds):
        self._check(
            self._dll.nako_player_seek(
                self._player, self._to_us(seconds)
            ),
            "seek",
        )

    def set_volume(self, volume):
        volume = max(0.0, min(1.0, float(volume)))
        self._check(
            self._dll.nako_player_set_volume(
                self._player, volume
            ),
            "set_volume",
        )

    def set_muted(self, muted):
        self._check(
            self._dll.nako_player_set_muted(
                self._player, int(bool(muted))
            ),
            "set_muted",
        )

    @property
    def position(self):
        return (
            self._dll.nako_player_get_position_us(self._player)
            / 1_000_000
        )

    @property
    def duration(self):
        return (
            self._dll.nako_player_get_duration_us(self._player)
            / 1_000_000
        )

    @property
    def state(self):
        return self._dll.nako_player_get_state(self._player)


    def pop_errors(self):
        errors = []

        while True:
            source_index = ctypes.c_int32()
            error_code = ctypes.c_int32()
            message = ctypes.create_string_buffer(1024)

            result = self._dll.nako_player_pop_error(
                self._player,
                ctypes.byref(source_index),
                ctypes.byref(error_code),
                message,
                len(message),
            )

            if result == 0:  # NAKO_OK
                errors.append({
                    "source_index": source_index.value,
                    "error_code": error_code.value,
                    "message": message.value.decode(
                        "utf-8", errors="replace"
                    ),
                })
            elif result == -6:  # NAKO_ERR_NOT_FOUND
                break
            else:
                raise RuntimeError(
                    f"nako_player_pop_error failed: {result}"
                )

        return errors

    def clear_errors(self):
        self._dll.nako_player_clear_errors(self._player)

    @staticmethod
    def _check(result, operation):
        if result != 0:
            raise RuntimeError(
                f"NakoPlayer {operation} falló: código {result}"
            )

    def close(self):
        if self._player:
            self._dll.nako_player_destroy(self._player)
            self._player = None

        if self._dll_directory is not None:
            self._dll_directory.close()
            self._dll_directory = None

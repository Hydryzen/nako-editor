
import ctypes
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DLL = ROOT / "out" / "engine.dll"
FFMPEG_BIN = Path(
    r"C:\Users\user\AppData\Local\NakoEditor\deps"
    r"\ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1\bin"
)
AUDIO = r"D:\music\Blow out.mp3"

if not DLL.exists():
    raise FileNotFoundError(DLL)

if not Path(AUDIO).is_file():
    raise FileNotFoundError(AUDIO)

# Mantener las rutas DLL disponibles durante la ejecución.
dll_dirs = [
    os.add_dll_directory(str(ROOT / "out")),
    os.add_dll_directory(str(FFMPEG_BIN)),
]

lib = ctypes.CDLL(str(DLL))

class NakoSource(ctypes.Structure):
    _fields_ = [
        ("path", ctypes.c_char_p),
        ("timeline_start_us", ctypes.c_int64),
        ("source_in_us", ctypes.c_int64),
        ("source_out_us", ctypes.c_int64),
        ("volume", ctypes.c_float),
        ("muted", ctypes.c_int32),
    ]

lib.nako_player_create.restype = ctypes.c_void_p
lib.nako_player_destroy.argtypes = [ctypes.c_void_p]

lib.nako_player_set_timeline.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(NakoSource), ctypes.c_int32
]
lib.nako_player_set_timeline.restype = ctypes.c_int

lib.nako_player_play.argtypes = [ctypes.c_void_p]
lib.nako_player_play.restype = ctypes.c_int

lib.nako_player_get_duration_us.argtypes = [ctypes.c_void_p]
lib.nako_player_get_duration_us.restype = ctypes.c_int64

lib.nako_player_get_position_us.argtypes = [ctypes.c_void_p]
lib.nako_player_get_position_us.restype = ctypes.c_int64

lib.nako_player_get_state.argtypes = [ctypes.c_void_p]
lib.nako_player_get_state.restype = ctypes.c_int32

lib.nako_player_pop_error.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_int32),
    ctypes.POINTER(ctypes.c_int32),
    ctypes.c_char_p,
    ctypes.c_int32,
]
lib.nako_player_pop_error.restype = ctypes.c_int

player = lib.nako_player_create()
if not player:
    raise RuntimeError("No se pudo crear NakoPlayer")

try:
    path_bytes = AUDIO.encode("utf-8")
    source = NakoSource(
        path_bytes, 0, 0, 0, 1.0, 0
    )

    print("Cargando archivo:", AUDIO)

    rc = lib.nako_player_set_timeline(
        player, ctypes.byref(source), 1
    )
    if rc != 0:
        raise RuntimeError(f"set_timeline devolvió {rc}")

    print("Esperando a que el motor abra el audio...")

    deadline = time.time() + 15
    duration = 0

    while time.time() < deadline:
        duration = lib.nako_player_get_duration_us(player)
        if duration > 0:
            break

        time.sleep(0.2)

    if duration <= 0:
        raise RuntimeError(
            "El motor no informó la duración del archivo en 15 segundos"
        )

    print(f"Duración: {duration / 1_000_000:.2f} segundos")

    rc = lib.nako_player_play(player)
    if rc != 0:
        raise RuntimeError(f"play devolvió {rc}")

    print("\nREPRODUCIENDO. Comprueba si escuchas el audio.")
    print("Pulsa Ctrl+C para terminar.\n")

    while True:
        position = lib.nako_player_get_position_us(player)
        state = lib.nako_player_get_state(player)

        print(
            f"\rPosición: {position / 1_000_000:.2f} s",
            end="", flush=True
        )

        if state == 3:
            print("\n\nReproducción terminada.")
            break

        time.sleep(0.25)

except KeyboardInterrupt:
    print("\nPrueba interrumpida.")

finally:
    lib.nako_player_destroy(player)
    print("Reproductor cerrado.")

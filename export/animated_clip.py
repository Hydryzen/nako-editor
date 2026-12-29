
"""Procesamiento por fotograma de clips con efectos animados."""

import math
import subprocess
from runtime_paths import ffmpeg_path
from effects.stack import active_ops, apply_ops


def has_animations(effects):
    """Indica si el clip tiene al menos una animación habilitada."""
    for effect in effects or []:
        if not effect.get("enabled", True):
            continue

        animations = effect.get("animations", {})
        if not isinstance(animations, dict):
            continue

        if any(
            isinstance(animation, dict) and animation.get("enabled", False)
            for animation in animations.values()
        ):
            return True

    return False


def render_animated_clip(
    source,
    output_path,
    fps,
    duration,
    timeline_start,
    effects,
    width,
    height,
    source_in=0.0,
    is_image=False,
):
    """Renderiza un clip animado a MOV con canal alfa."""

    fps = float(fps)
    duration = float(duration)
    timeline_start = float(timeline_start)
    width = int(width)
    height = int(height)

    if fps <= 0 or duration <= 0 or width <= 0 or height <= 0:
        raise ValueError("Parámetros inválidos para el clip animado.")

    frame_count = max(1, math.ceil(duration * fps))
    frame_bytes = width * height * 4

    decode_cmd = [
        ffmpeg_path(), "-v", "error", "-y",
    ]

    if is_image:
        decode_cmd += [
            "-loop", "1",
            "-framerate", str(fps),
            "-t", f"{duration:.9f}",
            "-i", source,
        ]
    else:
        decode_cmd += [
            "-ss", f"{source_in:.9f}",
            "-i", source,
            "-t", f"{duration:.9f}",
        ]

    decode_cmd += [
        "-vf",
        f"fps={fps},scale={width}:{height}:flags=bilinear,format=rgba",
        "-frames:v", str(frame_count),
        "-f", "rawvideo",
        "-pix_fmt", "rgba",
        "pipe:1",
    ]

    encode_cmd = [
        ffmpeg_path(), "-v", "error", "-y",
        "-f", "rawvideo",
        "-pix_fmt", "rgba",
        "-video_size", f"{width}x{height}",
        "-framerate", str(fps),
        "-i", "pipe:0",
        "-frames:v", str(frame_count),
        "-an",
        "-c:v", "qtrle",
        "-pix_fmt", "argb",
        output_path,
    ]

    decoder = None
    encoder = None

    try:
        decoder = subprocess.Popen(
            decode_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

        encoder = subprocess.Popen(
            encode_cmd,
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        for index in range(frame_count):
            frame_data = decoder.stdout.read(frame_bytes)

            if len(frame_data) != frame_bytes:
                raise RuntimeError(
                    f"FFmpeg no entregó el fotograma {index + 1} "
                    f"de {frame_count}."
                )

            import numpy as np

            rgba = np.frombuffer(
                frame_data, dtype=np.uint8
            ).reshape(height, width, 4).copy()

            time_seconds = timeline_start + index / fps
            ops = active_ops(effects, time_seconds)

            if ops:
                rgba = apply_ops(rgba, ops)

            encoder.stdin.write(rgba.tobytes())

        encoder.stdin.close()
        decoder.stdout.close()

        decode_code = decoder.wait()
        encode_stderr = encoder.stderr.read()
        encode_code = encoder.wait()

        if decode_code != 0:
            raise RuntimeError("FFmpeg no pudo decodificar el clip.")

        if encode_code != 0:
            raise RuntimeError(
                "FFmpeg no pudo codificar el clip animado: "
                + encode_stderr.decode("utf-8", errors="replace")
            )

    except Exception:
        for process in (decoder, encoder):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
        raise

    finally:
        for process in (decoder, encoder):
            if process is not None:
                for stream in (process.stdout, process.stdin, process.stderr):
                    if stream is not None and not stream.closed:
                        stream.close()

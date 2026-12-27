import math
import os
import shutil
import subprocess

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def _track_value(clip) -> int:
    t = getattr(clip, "track", 0)
    return 0 if t is None else int(t)


def _has_audio_stream(path: str) -> bool:
    if not shutil.which("ffprobe"):
        return True

    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_type",
                "-of", "csv=p=0",
                path,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        return bool(result.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        return False


def _compute_fade_maps(clips):
    fade_out_by_idx = {}
    fade_in_by_idx = {}

    for i, clip in enumerate(clips):
        trans = getattr(clip, "transition_after", None)
        if not trans or trans.get("type") != "fade":
            continue

        d = float(trans.get("duration", 0.5) or 0.0)
        if d <= 0:
            continue

        clip_dur = float(clip.source_out) - float(clip.source_in)
        fade_out_by_idx[i] = min(d, clip_dur)

        clip_track = _track_value(clip)
        clip_end = max(0.0, float(clip.timeline_start)) + clip_dur

        for j, other in enumerate(clips):
            if j == i:
                continue
            if _track_value(other) != clip_track:
                continue
            other_start = max(0.0, float(other.timeline_start))
            if abs(other_start - clip_end) <= 0.05:
                other_dur = float(other.source_out) - float(other.source_in)
                fade_in_by_idx[j] = min(d, other_dur)
                break

    return fade_out_by_idx, fade_in_by_idx


def export_project(project, output_path: str, output_res: tuple = None):
    if not shutil.which("ffmpeg"):
        raise RuntimeError(
            "FFmpeg not found in PATH. Install: winget install Gyan.FFmpeg"
        )

    clips = sorted(
        project.clips,
        key=lambda c: (_track_value(c), float(c.timeline_start)),
    )

    if not clips:
        raise ValueError("No clips to export")

    w, h = int(project.resolution[0]), int(project.resolution[1])
    fps = project.fps

    clip_meta = []
    total_duration = 0.0

    for clip in clips:
        start = max(0.0, float(clip.timeline_start))
        duration = float(clip.source_out) - float(clip.source_in)
        if duration <= 0:
            raise ValueError(f"Duración inválida en el clip: {clip.source}")

        end = start + duration
        if end > total_duration:
            total_duration = end

        ext = os.path.splitext(clip.source)[1].lower()
        is_image = ext in IMAGE_EXTENSIONS
        clip_meta.append((clip, start, duration, end, is_image))

    if total_duration <= 0:
        raise ValueError("Duración total inválida del proyecto")

    fade_out_by_idx, fade_in_by_idx = _compute_fade_maps(clips)

    inputs = []
    filters = [
        f"color=c=black:s={w}x{h}:r={fps}:d={total_duration:.6f},"
        f"format=rgba[base0]"
    ]

    input_idx = 0
    current_v = "base0"
    audio_labels = []

    for i, (clip, start, duration, end, is_image) in enumerate(clip_meta):
        in_idx = input_idx
        input_idx += 1

        if is_image:
            inputs += [
                "-loop", "1",
                "-framerate", str(fps),
                "-t", f"{duration:.6f}",
                "-i", clip.source,
            ]
            v_chain = [
                f"[{in_idx}:v]trim=duration={duration:.6f}",
                "setpts=PTS-STARTPTS",
                f"fps={fps}",
                "setsar=1",
                "format=rgba",
            ]
        else:
            inputs += ["-i", clip.source]
            v_chain = [
                f"[{in_idx}:v]trim=start={clip.source_in:.6f}:end={clip.source_out:.6f}",
                "setpts=PTS-STARTPTS",
                f"fps={fps}",
                "setsar=1",
                "format=rgba",
            ]

        # Dimensiones (idéntico a PreviewWidget._compute_clip_rect_for)
        raw_w = getattr(clip, "width", None)
        raw_h = getattr(clip, "height", None)
        if raw_w is not None and raw_h is not None and raw_w > 0 and raw_h > 0:
            draw_w = max(1, round(raw_w))
            draw_h = max(1, round(raw_h))
            v_chain.append(f"scale={draw_w}:{draw_h}")
        else:
            v_chain.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease")

        # Opacidad (idéntico a PreviewWidget._render_image_layers)
        raw_opacity = getattr(clip, "opacity", 1.0)
        opacity = (
            1.0
            if raw_opacity is None
            else max(0.0, min(1.0, float(raw_opacity)))
        )
        if opacity < 1.0 - 1e-6:
            v_chain.append(f"colorchannelmixer=aa={opacity:.6f}")

        # Rotación alrededor del centro del clip
        angle_deg = float(getattr(clip, "rotation", 0.0) or 0.0)
        if abs(angle_deg) >= 1e-6:
            rad = math.radians(angle_deg)
            v_chain.append(
                f"rotate={rad:.8f}:c=none:ow=rotw({rad:.8f}):oh=roth({rad:.8f})"
            )

        # Transición fade por capa (antes del desplazamiento de PTS)
        fade_in_d = fade_in_by_idx.get(i, 0.0)
        fade_out_d = fade_out_by_idx.get(i, 0.0)
        if fade_in_d > 0:
            v_chain.append(f"fade=t=in:st=0:d={fade_in_d:.6f}:alpha=1")
        if fade_out_d > 0:
            fade_out_st = max(0.0, duration - fade_out_d)
            v_chain.append(
                f"fade=t=out:st={fade_out_st:.6f}:d={fade_out_d:.6f}:alpha=1"
            )

        # Posicionamiento temporal
        v_chain.append(f"setpts=PTS-STARTPTS+{start:.6f}/TB")
        filters.append(",".join(v_chain) + f"[v{i}]")

        # Posición espacial respecto al centro del lienzo (centrado entero)
        rx = round(float(getattr(clip, "x", 0.0) or 0.0))
        ry = round(float(getattr(clip, "y", 0.0) or 0.0))
        next_base = f"base{i + 1}"
        filters.append(
            f"[{current_v}][v{i}]"
            f"overlay=x=trunc((W-w)/2){rx:+d}:y=trunc((H-h)/2){ry:+d}"
            f":enable='gte(t,{start:.6f})*lt(t,{end:.6f})'"
            f":eof_action=pass:shortest=0:format=auto[{next_base}]"
        )
        current_v = next_base

        # Audio del clip de vídeo (si corresponde y existe pista de audio)
        if (
            not is_image
            and not getattr(clip, "muted", False)
            and not getattr(clip, "audio_detached", False)
        ):
            raw_vol = getattr(clip, "volume", 1.0)
            vol = 1.0 if raw_vol is None else float(raw_vol)
            if vol > 0 and _has_audio_stream(clip.source):
                a_label = f"a{len(audio_labels)}"
                a_chain = [
                    f"[{in_idx}:a]atrim=start={clip.source_in:.6f}:end={clip.source_out:.6f}",
                    "asetpts=PTS-STARTPTS",
                    "aresample=48000",
                    "aformat=sample_fmts=fltp:channel_layouts=stereo",
                ]
                if abs(vol - 1.0) >= 1e-6:
                    a_chain.append(f"volume={vol:.6f}")
                if fade_in_d > 0:
                    a_chain.append(f"afade=t=in:st=0:d={fade_in_d:.6f}")
                if fade_out_d > 0:
                    fade_out_st = max(0.0, duration - fade_out_d)
                    a_chain.append(
                        f"afade=t=out:st={fade_out_st:.6f}:d={fade_out_d:.6f}"
                    )
                delay_ms = max(0, round(start * 1000))
                if delay_ms > 0:
                    a_chain.append(f"adelay={delay_ms}|{delay_ms}")

                filters.append(",".join(a_chain) + f"[{a_label}]")
                audio_labels.append(f"[{a_label}]")

    # Clips de audio independientes / desacoplados
    for ac in getattr(project, "audio_clips", []) or []:
        if getattr(ac, "muted", False):
            continue
        raw_vol = getattr(ac, "volume", 1.0)
        vol = 1.0 if raw_vol is None else float(raw_vol)
        if vol <= 0:
            continue
        ac_dur = float(ac.source_out) - float(ac.source_in)
        if ac_dur <= 0:
            continue
        if not _has_audio_stream(ac.source):
            continue

        in_idx = input_idx
        input_idx += 1
        inputs += ["-i", ac.source]

        ac_start = max(0.0, float(ac.timeline_start))
        a_label = f"a{len(audio_labels)}"
        a_chain = [
            f"[{in_idx}:a]atrim=start={ac.source_in:.6f}:end={ac.source_out:.6f}",
            "asetpts=PTS-STARTPTS",
            "aresample=48000",
            "aformat=sample_fmts=fltp:channel_layouts=stereo",
        ]
        if abs(vol - 1.0) >= 1e-6:
            a_chain.append(f"volume={vol:.6f}")
        delay_ms = max(0, round(ac_start * 1000))
        if delay_ms > 0:
            a_chain.append(f"adelay={delay_ms}|{delay_ms}")

        filters.append(",".join(a_chain) + f"[{a_label}]")
        audio_labels.append(f"[{a_label}]")

    # Conversión final a yuv420p (única, al terminar la composición)
    if output_res is not None:
        if not isinstance(output_res, (tuple, list)) or len(output_res) != 2:
            raise ValueError("output_res debe contener ancho y alto.")

        out_w, out_h = output_res

        if (
            isinstance(out_w, bool) or isinstance(out_h, bool)
            or not isinstance(out_w, int) or not isinstance(out_h, int)
            or out_w <= 0 or out_h <= 0
        ):
            raise ValueError("Resolución de salida inválida.")

        filters.append(
            f"[{current_v}]scale={out_w}:{out_h},format=yuv420p[vout]"
        )
    else:
        filters.append(
            f"[{current_v}]format=yuv420p[vout]"
        )

    # Base de silencio de duración exacta + mezcla sin normalización
    filters.append(
        f"anullsrc=r=48000:cl=stereo,"
        f"atrim=duration={total_duration:.6f},"
        f"asetpts=PTS-STARTPTS[abase]"
    )

    if audio_labels:
        filters.append(
            f"[abase]{''.join(audio_labels)}"
            f"amix=inputs={1 + len(audio_labels)}:duration=first:"
            f"dropout_transition=0:normalize=0,"
            f"atrim=duration={total_duration:.6f},"
            f"asetpts=PTS-STARTPTS[aout]"
        )
        audio_out = "aout"
    else:
        audio_out = "abase"

    cmd = [
        "ffmpeg",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(filters),
        "-map", "[vout]",
        "-map", f"[{audio_out}]",
        "-t", f"{total_duration:.6f}",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        output_path,
    ]

    subprocess.run(cmd, check=True)

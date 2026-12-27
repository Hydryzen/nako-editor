import math
import os
import shutil
import subprocess

from transitions.timing import compute_transition_plan, extended_clip_window

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def _track_value(clip) -> int:
    t = getattr(clip, "track", 0)
    return 0 if t is None else int(t)


def _probe_media_meta(path: str, cache: dict) -> tuple[bool, float]:
    """Devuelve (has_audio, duration_sec) usando ffprobe con caché."""
    if path in cache:
        return cache[path]
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTENSIONS:
        cache[path] = (False, 0.0)
        return cache[path]
    if not shutil.which("ffprobe"):
        cache[path] = (True, 0.0)
        return cache[path]

    has_audio = False
    duration = 0.0
    try:
        r_a = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_type",
                "-of", "csv=p=0",
                path,
            ],
            capture_output=True, text=True, check=True, timeout=15,
        )
        has_audio = bool(r_a.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        has_audio = False

    try:
        r_d = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "csv=p=0",
                path,
            ],
            capture_output=True, text=True, check=True, timeout=15,
        )
        val = r_d.stdout.strip()
        if val:
            duration = max(0.0, float(val))
    except (subprocess.SubprocessError, OSError, ValueError):
        duration = 0.0

    cache[path] = (has_audio, duration)
    return cache[path]


def _has_audio_stream(path: str) -> bool:
    return _probe_media_meta(path, {})[0]


def _collect_transitions(project):
    """Usa Project.transitions como única fuente de verdad (fallback solo para proyectos en memoria legados)."""
    transitions = list(getattr(project, "transitions", []) or [])
    if transitions:
        return transitions

    # Fallback de solo lectura si algún clip aún tiene transition_after sin pasar por Project.load()
    from project.models import Transition
    fallback = []
    clips = list(getattr(project, "clips", []) or [])
    for clip in clips:
        legacy = getattr(clip, "transition_after", None)
        if not isinstance(legacy, dict):
            continue
        d = float(legacy.get("duration", 0.5) or 0.0)
        if d <= 0:
            continue
        clip_dur = float(clip.source_out) - float(clip.source_in)
        clip_end = max(0.0, float(clip.timeline_start)) + clip_dur
        ct = _track_value(clip)
        for other in clips:
            if other.id == clip.id or _track_value(other) != ct:
                continue
            if abs(max(0.0, float(other.timeline_start)) - clip_end) <= 0.05:
                other_dur = float(other.source_out) - float(other.source_in)
                eff_d = min(d, clip_dur + other_dur)
                left = min(eff_d * 0.5, clip_dur)
                right = min(eff_d - left, other_dur)
                if left + right > 0:
                    fallback.append(
                        Transition(
                            id=f"legacy-{clip.id}",
                            type="cross_dissolve",
                            media_type="video",
                            from_clip_id=clip.id,
                            to_clip_id=other.id,
                            timeline_start=clip_end - left,
                            duration=left + right,
                        )
                    )
                break
    return fallback


def _build_plans(project, probe_cache):
    clips_by_id = {c.id: c for c in getattr(project, "clips", []) or []}
    audio_by_id = {a.id: a for a in getattr(project, "audio_clips", []) or []}

    v_left, v_right = {}, {}
    a_left, a_right = {}, {}
    va_left, va_right = {}, {}  # Crossfade sobre audio embebido de Cross Dissolve

    for tr in _collect_transitions(project):
        if tr.media_type == "video":
            fc = clips_by_id.get(tr.from_clip_id)
            tc = clips_by_id.get(tr.to_clip_id)
            if fc is None or tc is None:
                continue
            is_fi = os.path.splitext(fc.source)[1].lower() in IMAGE_EXTENSIONS
            is_ti = os.path.splitext(tc.source)[1].lower() in IMAGE_EXTENSIONS
            _, f_dur = _probe_media_meta(fc.source, probe_cache)
            max_out = None if is_fi else (max(f_dur, float(fc.source_out)) if f_dur > 0 else float(fc.source_out))
            plan = compute_transition_plan(tr, fc, tc, max_out_from=max_out, is_from_image=is_fi, is_to_image=is_ti)
            v_right[fc.id] = plan
            v_left[tc.id] = plan
            # También fundir audio embebido si ambos clips son vídeo con audio no desacoplado
            if (
                not is_fi and not is_ti
                and not getattr(fc, "audio_detached", False)
                and not getattr(tc, "audio_detached", False)
                and (tr.params or {}).get("audio_crossfade", True)
            ):
                va_right[fc.id] = plan
                va_left[tc.id] = plan
        elif tr.media_type == "audio":
            fa = audio_by_id.get(tr.from_clip_id)
            ta = audio_by_id.get(tr.to_clip_id)
            if fa is None or ta is None:
                continue
            _, f_dur = _probe_media_meta(fa.source, probe_cache)
            max_out = max(f_dur, float(fa.source_out)) if f_dur > 0 else float(fa.source_out)
            plan = compute_transition_plan(tr, fa, ta, max_out_from=max_out, is_from_image=False, is_to_image=False)
            a_right[fa.id] = plan
            a_left[ta.id] = plan

    return v_left, v_right, va_left, va_right, a_left, a_right


def _append_video_transition_fades(v_chain, ext_start, left_plan, right_plan):
    if left_plan is not None:
        if left_plan["has_overlap"]:
            st = max(0.0, left_plan["ov_start"] - ext_start)
            d = left_plan["ov_end"] - left_plan["ov_start"]
            if d > 1e-5:
                v_chain.append(f"fade=t=in:st={st:.6f}:d={d:.6f}:alpha=1")
        else:
            st = max(0.0, left_plan["cut"] - ext_start)
            d = left_plan["t_end"] - left_plan["cut"]
            if d > 1e-5:
                v_chain.append(f"fade=t=in:st={st:.6f}:d={d:.6f}:alpha=1")

    if right_plan is not None and not right_plan["has_overlap"]:
        st = max(0.0, right_plan["t_start"] - ext_start)
        d = right_plan["cut"] - right_plan["t_start"]
        if d > 1e-5:
            v_chain.append(f"fade=t=out:st={st:.6f}:d={d:.6f}:alpha=1")


def _append_audio_transition_fades(a_chain, ext_start, left_plan, right_plan):
    if left_plan is not None:
        if left_plan["has_overlap"]:
            st = max(0.0, left_plan["ov_start"] - ext_start)
            d = left_plan["ov_end"] - left_plan["ov_start"]
        else:
            st = max(0.0, left_plan["cut"] - ext_start)
            d = left_plan["t_end"] - left_plan["cut"]
        if d > 1e-5:
            a_chain.append(f"afade=t=in:st={st:.6f}:d={d:.6f}")

    if right_plan is not None:
        if right_plan["has_overlap"]:
            st = max(0.0, right_plan["ov_start"] - ext_start)
            d = right_plan["ov_end"] - right_plan["ov_start"]
        else:
            st = max(0.0, right_plan["t_start"] - ext_start)
            d = right_plan["cut"] - right_plan["t_start"]
        if d > 1e-5:
            a_chain.append(f"afade=t=out:st={st:.6f}:d={d:.6f}")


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
    probe_cache = {}

    v_left, v_right, va_left, va_right, a_left, a_right = _build_plans(project, probe_cache)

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

    for ac in getattr(project, "audio_clips", []) or []:
        ac_end = max(0.0, float(ac.timeline_start)) + max(0.0, float(ac.source_out) - float(ac.source_in))
        if ac_end > total_duration:
            total_duration = ac_end

    if total_duration <= 0:
        raise ValueError("Duración total inválida del proyecto")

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

        lp = v_left.get(clip.id)
        rp = v_right.get(clip.id)
        ext_start, ext_in, ext_out, ext_end = extended_clip_window(clip, lp, rp, is_image=is_image)
        ext_dur = max(0.001, ext_end - ext_start)

        if is_image:
            inputs += [
                "-loop", "1",
                "-framerate", str(fps),
                "-t", f"{ext_dur:.6f}",
                "-i", clip.source,
            ]
            v_chain = [
                f"[{in_idx}:v]trim=duration={ext_dur:.6f}",
                "setpts=PTS-STARTPTS",
                f"fps={fps}",
                "setsar=1",
                "format=rgba",
            ]
        else:
            inputs += ["-i", clip.source]
            v_chain = [
                f"[{in_idx}:v]trim=start={ext_in:.6f}:end={ext_out:.6f}",
                "setpts=PTS-STARTPTS",
                f"fps={fps}",
                "setsar=1",
                "format=rgba",
            ]

        # Dimensiones
        raw_w = getattr(clip, "width", None)
        raw_h = getattr(clip, "height", None)
        if raw_w is not None and raw_h is not None and raw_w > 0 and raw_h > 0:
            draw_w = max(1, round(raw_w))
            draw_h = max(1, round(raw_h))
            v_chain.append(f"scale={draw_w}:{draw_h}")
        else:
            v_chain.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease")

        # Opacidad
        raw_opacity = getattr(clip, "opacity", 1.0)
        opacity = 1.0 if raw_opacity is None else max(0.0, min(1.0, float(raw_opacity)))
        if opacity < 1.0 - 1e-6:
            v_chain.append(f"colorchannelmixer=aa={opacity:.6f}")

        # Rotación
        angle_deg = float(getattr(clip, "rotation", 0.0) or 0.0)
        if abs(angle_deg) >= 1e-6:
            rad = math.radians(angle_deg)
            v_chain.append(
                f"rotate={rad:.8f}:c=none:ow=rotw({rad:.8f}):oh=roth({rad:.8f})"
            )

        # Cross Dissolve real (o fade sin handles) antes del desplazamiento PTS
        _append_video_transition_fades(v_chain, ext_start, lp, rp)

        # Posicionamiento temporal
        v_chain.append(f"setpts=PTS-STARTPTS+{ext_start:.6f}/TB")
        filters.append(",".join(v_chain) + f"[v{i}]")

        rx = round(float(getattr(clip, "x", 0.0) or 0.0))
        ry = round(float(getattr(clip, "y", 0.0) or 0.0))
        next_base = f"base{i + 1}"
        filters.append(
            f"[{current_v}][v{i}]"
            f"overlay=x=trunc((W-w)/2){rx:+d}:y=trunc((H-h)/2){ry:+d}"
            f":enable='gte(t,{ext_start:.6f})*lt(t,{ext_end:.6f})'"
            f":eof_action=pass:shortest=0:format=auto[{next_base}]"
        )
        current_v = next_base

        # Audio del clip de vídeo (con crossfade embebido si aplica)
        if (
            not is_image
            and not getattr(clip, "muted", False)
            and not getattr(clip, "audio_detached", False)
        ):
            raw_vol = getattr(clip, "volume", 1.0)
            vol = 1.0 if raw_vol is None else float(raw_vol)
            has_a, _ = _probe_media_meta(clip.source, probe_cache)
            if vol > 0 and has_a:
                alp = va_left.get(clip.id)
                arp = va_right.get(clip.id)
                a_ext_start, a_ext_in, a_ext_out, _ = extended_clip_window(clip, alp, arp, is_image=False)
                a_label = f"a{len(audio_labels)}"
                a_chain = [
                    f"[{in_idx}:a]atrim=start={a_ext_in:.6f}:end={a_ext_out:.6f}",
                    "asetpts=PTS-STARTPTS",
                    "aresample=48000",
                    "aformat=sample_fmts=fltp:channel_layouts=stereo",
                ]
                if abs(vol - 1.0) >= 1e-6:
                    a_chain.append(f"volume={vol:.6f}")
                _append_audio_transition_fades(a_chain, a_ext_start, alp, arp)
                delay_ms = max(0, round(a_ext_start * 1000))
                if delay_ms > 0:
                    a_chain.append(f"adelay={delay_ms}|{delay_ms}")

                filters.append(",".join(a_chain) + f"[{a_label}]")
                audio_labels.append(f"[{a_label}]")

    # Clips de audio independientes / desacoplados (con Crossfade)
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
        has_a, _ = _probe_media_meta(ac.source, probe_cache)
        if not has_a:
            continue

        in_idx = input_idx
        input_idx += 1
        inputs += ["-i", ac.source]

        alp = a_left.get(ac.id)
        arp = a_right.get(ac.id)
        a_ext_start, a_ext_in, a_ext_out, _ = extended_clip_window(ac, alp, arp, is_image=False)

        a_label = f"a{len(audio_labels)}"
        a_chain = [
            f"[{in_idx}:a]atrim=start={a_ext_in:.6f}:end={a_ext_out:.6f}",
            "asetpts=PTS-STARTPTS",
            "aresample=48000",
            "aformat=sample_fmts=fltp:channel_layouts=stereo",
        ]
        if abs(vol - 1.0) >= 1e-6:
            a_chain.append(f"volume={vol:.6f}")
        _append_audio_transition_fades(a_chain, a_ext_start, alp, arp)
        delay_ms = max(0, round(a_ext_start * 1000))
        if delay_ms > 0:
            a_chain.append(f"adelay={delay_ms}|{delay_ms}")

        filters.append(",".join(a_chain) + f"[{a_label}]")
        audio_labels.append(f"[{a_label}]")

    # Conversión final a yuv420p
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
        filters.append(f"[{current_v}]scale={out_w}:{out_h},format=yuv420p[vout]")
    else:
        filters.append(f"[{current_v}]format=yuv420p[vout]")

    # Base de silencio + mezcla sin normalización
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
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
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
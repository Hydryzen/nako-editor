from runtime_paths import ffmpeg_path, ffprobe_path
from effects.stack import ffmpeg_filters, has_animations
from platform_support import IS_MOBILE
import json
import math
import os
import subprocess
import tempfile
from export.animated_clip import render_animated_clip
from transitions.timing import (
    DIRECTIONS, build_plans, circle_mask, extended_clip_window, role_window, wipe_rect,
)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
MAX_COMMAND_LENGTH = 30000
MAX_CLIPS_WITH_DECODE_OPTS = 300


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
    if not ffprobe_path():
        cache[path] = (True, 0.0)
        return cache[path]

    has_audio = False
    duration = 0.0
    try:
        r_a = subprocess.run(
            [
                ffprobe_path(), "-v", "error",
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
                ffprobe_path(), "-v", "error",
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


def _probe_size(path: str) -> tuple[int, int]:
    """Tamaño de presentación (ffmpeg aplica la rotación al decodificar)."""
    try:
        r = subprocess.run(
            [
                ffprobe_path(), "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height:stream_side_data=rotation",
                "-of", "json", path,
            ],
            capture_output=True, text=True, check=True, timeout=15,
        )
        stream = json.loads(r.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        for side in stream.get("side_data_list", []):
            if abs(int(side.get("rotation", 0))) % 180 == 90:
                width, height = height, width
        return width, height
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, IndexError):
        return 0, 0


def _build_plans(project, probe_cache):
    """Misma planificación que el preview (transitions.timing.build_plans)."""
    def max_out(item):
        duration = _probe_media_meta(item.source, probe_cache)[1]
        return max(duration, float(item.source_out)) if duration > 0 else None

    sizes = {}

    def size(clip):
        if clip.source not in sizes:
            sizes[clip.source] = _probe_size(clip.source)
        return sizes[clip.source]

    plans = build_plans(project, max_out, size)
    return tuple(plans[k] for k in ("v_left", "v_right", "va_left", "va_right", "a_left", "a_right"))


def _video_effects(plans_by_role, ext_start):
    """(plan, rol, tipo, familia, inicio, fin) en tiempo local del clip."""
    for role, plan in plans_by_role:
        if plan is None:
            continue
        start, end = role_window(plan, role)
        if end - start > 1e-5:
            kind = plan["type"]
            yield plan, role, kind, kind.split("_", 1)[0], start - ext_start, end - ext_start


def _append_video_transition_filters(v_chain, label, ext_start, left_plan, right_plan, canvas_w, canvas_h, rx, ry):
    for plan, role, kind, family, a, b in _video_effects((("to", left_plan), ("from", right_plan)), ext_start):
        way = "in" if role == "to" else "out"
        fade = f"fade=t={way}:st={max(0.0, a):.6f}:d={b - a:.6f}"
        if kind == "fade_white":
            v_chain.append(f"{fade}:color=white")
        elif family in ("wipe", "circle"):
            p = f"clip((T-({a:.6f}))/{b - a:.6f},0,1)"
            # Coordenadas del lienzo: el clip se superpone centrado y desplazado (rx, ry).
            cx = f"(X+trunc(({canvas_w}-W)/2)+({rx}))"
            cy = f"(Y+trunc(({canvas_h}-H)/2)+({ry}))"
            if family == "wipe":
                x0, y0, x1, y1 = wipe_rect(kind, role, p)
                keep = (f"gte({cx},{canvas_w}*{x0})*lt({cx},{canvas_w}*{x1})"
                        f"*gte({cy},{canvas_h}*{y0})*lt({cy},{canvas_h}*{y1})")
            else:
                radius, inside = circle_mask(kind, role, p)
                op = "lt" if inside else "gte"
                keep = (f"{op}(hypot({cx}-{canvas_w / 2},{cy}-{canvas_h / 2}),"
                        f"{math.hypot(canvas_w, canvas_h) / 2:.6f}*{radius})")
            # Solo se recalcula el canal alfa: mucho más rápido que geq sobre RGBA.
            tag = f"{label}{role}"
            v_chain.append(
                f"split[{tag}c][{tag}a];"
                f"[{tag}a]alphaextract,geq=lum='lum(X,Y)*{keep}'"
                f":enable='between(t,{a:.6f},{b:.6f})'[{tag}m];"
                f"[{tag}c][{tag}m]alphamerge"
            )
        elif family != "slide":
            # Con solape el saliente solo se desvanece si el entrante no lo tapa.
            if role == "to" or not (plan["has_overlap"] and plan["from_covered"]):
                v_chain.append(f"{fade}:alpha=1")


def _slide_offsets(left_plan, right_plan, canvas_w, canvas_h):
    """Expresiones que se suman a la posición del overlay (t = tiempo del timeline)."""
    x_terms, y_terms = "", ""
    for _plan, role, kind, family, a, b in _video_effects((("to", left_plan), ("from", right_plan)), 0.0):
        if family != "slide":
            continue
        p = f"clip((t-{a:.6f})/{b - a:.6f},0,1)"
        k = p if role == "from" else f"({p}-1)"
        vx, vy = DIRECTIONS[kind.split("_", 1)[1]]
        if vx:
            x_terms += f"+({vx * canvas_w}*{k})"
        if vy:
            y_terms += f"+({vy * canvas_h}*{k})"
    return x_terms, y_terms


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
    if not ffmpeg_path():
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

    for tc in getattr(project, "text_clips", []):
        total_duration = max(total_duration, tc.timeline_start + tc.duration)

    if total_duration <= 0:
        raise ValueError("Duración total inválida del proyecto")

    inputs = []
    filters = [
        f"color=c=black:s={w}x{h}:r={fps}:d={total_duration:.6f},"
        f"format=rgba[base0]"
    ]

    # Cada hilo de decodificación retiene un fotograma por entrada. El límite evita
    # alargar la orden en proyectos enormes (ver MAX_COMMAND_LENGTH).
    decode_opts = ["-threads", "2"] if len(clip_meta) <= MAX_CLIPS_WITH_DECODE_OPTS else []

    input_idx = 0
    current_v = "base0"
    audio_labels = []
    animated_temp = tempfile.TemporaryDirectory(prefix="nako_animated_")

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
        else:
            inputs += [*decode_opts, "-i", clip.source]

        # El índice original se conserva para el audio.
        raw_w = getattr(clip, "width", None)
        raw_h = getattr(clip, "height", None)

        if raw_w is not None and raw_h is not None and raw_w > 0 and raw_h > 0:
            draw_w = max(1, round(raw_w))
            draw_h = max(1, round(raw_h))
        else:
            source_w, source_h = _probe_size(clip.source)
            scale = min(w / source_w, h / source_h)
            draw_w = max(1, round(source_w * scale))
            draw_h = max(1, round(source_h * scale))

        if has_animations(clip.effects):
            animated_path = os.path.join(
                animated_temp.name,
                f"clip_{i}.mov",
            )

            render_animated_clip(
                source=clip.source,
                output_path=animated_path,
                fps=fps,
                duration=ext_dur,
                timeline_start=ext_start,
                effects=clip.effects,
                width=draw_w,
                height=draw_h,
                source_in=ext_in,
                is_image=is_image,
            )

            video_idx = input_idx
            inputs += [*decode_opts, "-i", animated_path]
            input_idx += 1

            v_chain = [
                f"[{video_idx}:v]setpts=PTS-STARTPTS",
                "setsar=1",
                "format=rgba",
            ]

        else:
            if is_image:
                v_chain = [
                    f"[{in_idx}:v]trim=duration={ext_dur:.6f}",
                    "setpts=PTS-STARTPTS",
                    f"fps={fps}",
                    "setsar=1",
                    "format=rgba",
                ]
            else:
                v_chain = [
                    f"[{in_idx}:v]trim=start={ext_in:.6f}:end={ext_out:.6f}",
                    "setpts=PTS-STARTPTS",
                    f"fps={fps}",
                    "setsar=1",
                    "format=rgba",
                ]

            v_chain.append(f"scale={draw_w}:{draw_h}")
            v_chain.extend(ffmpeg_filters(clip.effects, f"fx{i}"))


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

        rx = round(float(getattr(clip, "x", 0.0) or 0.0))
        ry = round(float(getattr(clip, "y", 0.0) or 0.0))

        # Efectos de transición antes del desplazamiento PTS
        _append_video_transition_filters(v_chain, f"m{i}", ext_start, lp, rp, w, h, rx, ry)

        # Posicionamiento temporal
        v_chain.append(f"setpts=PTS-STARTPTS+{ext_start:.6f}/TB")
        filters.append(",".join(v_chain) + f"[v{i}]")

        slide_x, slide_y = _slide_offsets(lp, rp, w, h)
        next_base = f"base{i + 1}"
        filters.append(
            f"[{current_v}][v{i}]"
            f"overlay=x='trunc((W-w)/2){rx:+d}{slide_x}':y='trunc((H-h)/2){ry:+d}{slide_y}'"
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

    from export.text_overlay import append_text_overlays, remove_text_temp
    current_v, text_dir = append_text_overlays(
        project, inputs, filters, current_v, input_idx, total_duration, fps
    )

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
        ffmpeg_path(), "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-map", f"[{audio_out}]",
        "-t", f"{total_duration:.6f}",
        "-c:v", "libopenh264",
        "-b:v", "5M",
        "-maxrate", "8M",
        "-bufsize", "10M",
        "-c:a", "aac",
        "-b:a", "128k",
        output_path,
    ]
    # Windows admite 32 767 caracteres por orden. Si se acerca, el grafo se pasa en
    # un archivo (requiere FFmpeg 7 o posterior; los proyectos cortos no cambian).
    if len(subprocess.list2cmdline(cmd)) > MAX_COMMAND_LENGTH:
        graph_path = os.path.join(animated_temp.name, "filtros.txt")
        with open(graph_path, "w", encoding="utf-8") as f:
            f.write(";".join(filters))
        at = cmd.index("-filter_complex")
        cmd[at:at + 2] = ["-/filter_complex", graph_path]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace"
        )
        if result.returncode != 0:
            from pathlib import Path
            folder = Path.home() / "Desktop"
            if not folder.is_dir():   # p. ej. Escritorio redirigido a OneDrive
                folder = Path(tempfile.gettempdir())
            log_path = folder / "nako_ffmpeg_error.txt"
            log_path.write_text(
                            result.stdout + "\n" + result.stderr,
                            encoding="utf-8"
                        )
            detail = f"Diagnóstico guardado en:\n{log_path}"
            if IS_MOBILE:      # el registro queda en una carpeta que no se puede abrir
                detail = result.stderr[-800:]
            raise RuntimeError(f"Error de FFmpeg ({result.returncode}).\n{detail}")
    finally:
        try:
            remove_text_temp(text_dir)
        finally:
            animated_temp.cleanup()

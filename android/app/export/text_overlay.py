"""Superpone los textos, renderizados por Qt como PNG, en el grafo de FFmpeg."""
import os
import shutil
import tempfile

from ui.text_render import canvas_position, render_text_image


def append_text_overlays(project, inputs, filters, current_v, input_idx, total_duration, fps):
    """Modifica inputs/filters. Devuelve (etiqueta de vídeo, carpeta temporal o None)."""
    canvas_w, canvas_h = int(project.resolution[0]), int(project.resolution[1])
    clips = sorted(
        (c for c in getattr(project, "text_clips", [])
         if c.text.strip() and c.timeline_start < total_duration),
        key=lambda c: (c.track, c.timeline_start),
    )
    if not clips:
        return current_v, None
    folder = tempfile.mkdtemp(prefix="nako_text_")
    for i, clip in enumerate(clips):
        path = os.path.join(folder, f"text{i}.png")
        if not render_text_image(clip).save(path, "PNG"):
            shutil.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"No se pudo generar la imagen del texto: {clip.text[:40]}")
        start = clip.timeline_start
        end = start + clip.duration
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{clip.duration:.6f}", "-i", path]
        x, y = canvas_position(clip, canvas_w, canvas_h)
        filters.append(f"[{input_idx}:v]format=rgba,setpts=PTS-STARTPTS+{start:.6f}/TB[txt{i}]")
        filters.append(
            f"[{current_v}][txt{i}]overlay=x={x}:y={y}"
            f":enable='gte(t,{start:.6f})*lt(t,{end:.6f})'"
            f":eof_action=pass:shortest=0:format=auto[textbase{i}]"
        )
        current_v = f"textbase{i}"
        input_idx += 1
    return current_v, folder


def remove_text_temp(folder):
    if folder:
        shutil.rmtree(folder, ignore_errors=True)

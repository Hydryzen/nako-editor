"""Planificación temporal de transiciones, única para edición, preview y exportación.

Sin dependencias de Qt para poder importarse desde export/exporter.py,
playback/controller.py y timeline/editing.py.

Tipos:
  cross_dissolve / crossfade  mezcla de los dos clips; consume handles reales.
                              Si no existe ningún handle, pasa por negro/silencio.
  fade                        comportamiento antiguo: fundido a negro y desde negro;
                              nunca consume handles.
"""

import math
import os
from typing import Callable, Optional

EPS = 1e-6
MIN_TRANSITION_DURATION = 0.05
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def is_image_source(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXTENSIONS


def clip_length(item) -> float:
    return max(0.0, float(item.source_out) - float(item.source_in))


def cut_time(from_clip) -> float:
    return max(0.0, float(from_clip.timeline_start)) + clip_length(from_clip)


def side_limits(tr_type, from_clip, to_clip, max_out_from: Optional[float]):
    """(máximo antes del corte, máximo después del corte, hay_mezcla).

    Antes del corte se necesita material previo del clip entrante; después del
    corte, material posterior del saliente. Las imágenes no tienen ese límite.
    max_out_from=None (duración desconocida) equivale a no tener material extra.
    """
    from_dur, to_dur = clip_length(from_clip), clip_length(to_clip)
    if tr_type == "fade":
        return from_dur, to_dur, False

    head = math.inf if is_image_source(to_clip.source) else max(0.0, float(to_clip.source_in))
    if is_image_source(from_clip.source):
        tail = math.inf
    elif max_out_from is None:
        tail = 0.0
    else:
        tail = max(0.0, float(max_out_from) - float(from_clip.source_out))

    left, right = min(from_dur, head), min(to_dur, tail)
    if left + right >= MIN_TRANSITION_DURATION - EPS:
        return left, right, True
    return from_dur, to_dur, False


def fit_sides(left: float, right: float, left_max: float, right_max: float):
    """Ajusta los dos lados a sus máximos conservando la duración total si cabe."""
    left_max, right_max = max(0.0, left_max), max(0.0, right_max)
    total = min(max(0.0, left) + max(0.0, right), left_max + right_max)
    new_left = min(max(0.0, left), left_max)
    new_right = min(total - new_left, right_max)
    new_left = min(total - new_right, left_max)
    return new_left, new_right


def transition_sides(tr, cut: float):
    """(antes, después) del corte. 'lead' es relativo y sobrevive a mover los clips."""
    duration = max(0.0, float(tr.duration))
    lead = getattr(tr, "lead", None)
    if lead is None:
        lead = cut - float(tr.timeline_start)
    lead = max(0.0, min(duration, float(lead)))
    return lead, duration - lead


def compute_transition_plan(tr, from_clip, to_clip, max_out_from: Optional[float] = None) -> dict:
    cut = cut_time(from_clip)
    left, right = transition_sides(tr, cut)
    left_max, right_max, mix = side_limits(tr.type, from_clip, to_clip, max_out_from)
    left, right = fit_sides(left, right, left_max, right_max)
    mix = mix and (left + right) > EPS
    return {
        "transition_id": tr.id,
        "type": tr.type,
        "media_type": tr.media_type,
        "from_clip_id": from_clip.id,
        "to_clip_id": to_clip.id,
        "cut": cut,
        "t_start": cut - left,
        "t_end": cut + right,
        "ov_start": cut - left,
        "ov_end": cut + right,
        "ov_left": left if mix else 0.0,
        "ov_right": right if mix else 0.0,
        "has_overlap": mix,
        "from_covered": True,
    }


def _clip_rect(clip, media_size, canvas):
    cw, ch = canvas
    w, h = getattr(clip, "width", None), getattr(clip, "height", None)
    if not (w and h and w > 0 and h > 0):
        mw, mh = media_size
        scale = min(cw / mw, ch / mh)
        w, h = mw * scale, mh * scale
    x = (cw - w) / 2 + float(getattr(clip, "x", 0.0) or 0.0)
    y = (ch - h) / 2 + float(getattr(clip, "y", 0.0) or 0.0)
    return x, y, x + w, y + h


def _incoming_covers(from_clip, to_clip, canvas, size_fn) -> bool:
    """¿El clip entrante, ya opaco, tapa por completo al saliente?"""
    opacity = getattr(to_clip, "opacity", 1.0)
    if opacity is not None and float(opacity) < 1.0 - 1e-6:
        return False
    if to_clip.source.lower().endswith(".png"):   # puede tener transparencia
        return False
    if size_fn is None:
        return True
    from_size, to_size = size_fn(from_clip), size_fn(to_clip)
    if not from_size or not to_size or min(*from_size, *to_size) <= 0:
        return True
    a = _clip_rect(from_clip, from_size, canvas)
    b = _clip_rect(to_clip, to_size, canvas)
    angle_a = float(getattr(from_clip, "rotation", 0.0) or 0.0)
    angle_b = float(getattr(to_clip, "rotation", 0.0) or 0.0)
    if abs(angle_a) > 1e-6 or abs(angle_b) > 1e-6:
        return abs(angle_a - angle_b) < 1e-6 and all(abs(p - q) <= 2 for p, q in zip(a, b))
    return b[0] <= a[0] + 2 and b[1] <= a[1] + 2 and b[2] >= a[2] - 2 and b[3] >= a[3] - 2


def build_plans(project, max_out_fn: Callable, size_fn: Optional[Callable] = None) -> dict:
    """Planes de todas las transiciones del proyecto.

    max_out_fn(item) -> duración real del medio en segundos, o None.
    size_fn(clip)    -> (ancho, alto) del medio, o None.
    """
    clips = {c.id: c for c in project.clips}
    audios = {a.id: a for a in project.audio_clips}
    plans = {
        "video": [], "audio": [],
        "v_left": {}, "v_right": {},     # imagen de los clips de vídeo
        "va_left": {}, "va_right": {},   # audio embebido de esos clips
        "a_left": {}, "a_right": {},     # clips de audio independientes
    }
    canvas = tuple(int(v) for v in project.resolution)

    for tr in getattr(project, "transitions", None) or []:
        if tr.media_type not in ("video", "audio"):
            continue
        source = clips if tr.media_type == "video" else audios
        fc, tc = source.get(tr.from_clip_id), source.get(tr.to_clip_id)
        if fc is None or tc is None:
            continue
        max_out = None if is_image_source(fc.source) else max_out_fn(fc)
        plan = compute_transition_plan(tr, fc, tc, max_out)

        if tr.media_type == "audio":
            plans["audio"].append(plan)
            plans["a_right"][fc.id] = plan
            plans["a_left"][tc.id] = plan
            continue

        if plan["has_overlap"]:
            plan["from_covered"] = _incoming_covers(fc, tc, canvas, size_fn)
        plans["video"].append(plan)
        plans["v_right"][fc.id] = plan
        plans["v_left"][tc.id] = plan
        if (
            not is_image_source(fc.source) and not is_image_source(tc.source)
            and not getattr(fc, "audio_detached", False)
            and not getattr(tc, "audio_detached", False)
            and (tr.params or {}).get("audio_crossfade", True)
        ):
            plans["audio"].append(plan)
            plans["va_right"][fc.id] = plan
            plans["va_left"][tc.id] = plan
    return plans


def _ramp(t: float, start: float, end: float) -> float:
    if end - start <= EPS:
        return 1.0 if t >= end else 0.0
    return max(0.0, min(1.0, (t - start) / (end - start)))


def eval_video_factor(plan: dict, role: str, t: float) -> float:
    """Opacidad [0..1] que la transición aplica a un clip en el instante t."""
    ts, te, cut = plan["t_start"], plan["t_end"], plan["cut"]
    if plan["has_overlap"]:
        p = _ramp(t, ts, te)
        if role == "to":
            return p
        # Si el entrante lo tapa todo, el saliente queda opaco (brillo constante).
        return 1.0 if plan["from_covered"] else 1.0 - p
    if role == "from":
        return 1.0 if cut - ts <= EPS else 1.0 - _ramp(t, ts, cut)
    return 1.0 if te - cut <= EPS else _ramp(t, cut, te)


def eval_audio_factor(plan: dict, role: str, t: float) -> float:
    """Ganancia [0..1]; lineal, igual que afade en la exportación."""
    ts, te, cut = plan["t_start"], plan["t_end"], plan["cut"]
    if plan["has_overlap"]:
        p = _ramp(t, ts, te)
        return p if role == "to" else 1.0 - p
    if role == "from":
        return 1.0 if cut - ts <= EPS else 1.0 - _ramp(t, ts, cut)
    return 1.0 if te - cut <= EPS else _ramp(t, cut, te)


def extended_clip_window(clip, left_plan: Optional[dict], right_plan: Optional[dict], is_image: bool = False):
    """Devuelve (ext_start, ext_in, ext_out, ext_end) extendiendo solo con handles reales."""
    base_start = max(0.0, float(clip.timeline_start))
    base_in = float(clip.source_in)
    base_out = float(clip.source_out)
    base_end = base_start + max(0.0, base_out - base_in)

    ext_left = float(left_plan["ov_left"]) if (left_plan and left_plan["has_overlap"]) else 0.0
    ext_right = float(right_plan["ov_right"]) if (right_plan and right_plan["has_overlap"]) else 0.0

    ext_start = max(0.0, base_start - ext_left)
    actual_left = base_start - ext_start
    ext_end = base_end + ext_right

    if is_image:
        return ext_start, 0.0, ext_end - ext_start, ext_end
    return ext_start, max(0.0, base_in - actual_left), base_out + ext_right, ext_end

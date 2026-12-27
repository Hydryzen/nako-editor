"""Cálculos temporales compartidos entre reproducción y exportación.

Sin dependencias de Qt para poder importarse tanto desde export/exporter.py
como desde playback/controller.py.
"""

from typing import Optional

EPS = 1e-6


def compute_transition_plan(
    tr,
    from_clip,
    to_clip,
    max_out_from: Optional[float] = None,
    is_from_image: bool = False,
    is_to_image: bool = False,
) -> dict:
    from_start = max(0.0, float(from_clip.timeline_start))
    from_dur = max(0.0, float(from_clip.source_out) - float(from_clip.source_in))
    cut = from_start + from_dur

    to_start = max(0.0, float(to_clip.timeline_start))
    to_dur = max(0.0, float(to_clip.source_out) - float(to_clip.source_in))
    to_end = to_start + to_dur

    ts = max(from_start, float(tr.timeline_start))
    te = min(to_end, float(tr.timeline_start) + max(0.0, float(tr.duration)))
    if ts > cut:
        ts = cut
    if te < cut:
        te = cut

    req_left = max(0.0, cut - ts)
    req_right = max(0.0, te - cut)

    # Handle izquierdo de to_clip (cuánto antes del corte tiene material real)
    if is_to_image:
        avail_left = req_left
    else:
        avail_left = max(0.0, float(to_clip.source_in))
    ov_left = min(req_left, avail_left)

    # Handle derecho de from_clip (cuánto después del corte tiene material real)
    if is_from_image:
        avail_right = req_right
    elif max_out_from is None:
        avail_right = 0.0
    else:
        avail_right = max(0.0, float(max_out_from) - float(from_clip.source_out))
    ov_right = min(req_right, avail_right)

    ov_start = cut - ov_left
    ov_end = cut + ov_right
    has_overlap = (ov_end - ov_start) > EPS

    return {
        "transition_id": tr.id,
        "type": tr.type,
        "media_type": tr.media_type,
        "from_clip_id": from_clip.id,
        "to_clip_id": to_clip.id,
        "cut": cut,
        "t_start": ts,
        "t_end": te,
        "ov_start": ov_start,
        "ov_end": ov_end,
        "ov_left": ov_left,
        "ov_right": ov_right,
        "has_overlap": has_overlap,
        "is_from_image": is_from_image,
        "is_to_image": is_to_image,
        "params": dict(getattr(tr, "params", None) or {}),
    }


def eval_video_factor(plan: dict, role: str, t: float) -> float:
    """Factor multiplicativo de opacidad [0..1] para Cross Dissolve sin caída de brillo."""
    ts = plan["t_start"]
    te = plan["t_end"]
    cut = plan["cut"]
    if t < ts - EPS or t > te + EPS:
        return 1.0

    if plan["has_overlap"]:
        ov_start = plan["ov_start"]
        ov_end = plan["ov_end"]
        dur = ov_end - ov_start
        if dur <= EPS:
            return 1.0
        if role == "from":
            # Porter-Duff linear cross-dissolve: el clip saliente permanece opaco
            # mientras el entrante funde de 0 -> 1 encima (brillo constante).
            return 1.0
        if t <= ov_start:
            return 0.0
        if t >= ov_end:
            return 1.0
        return max(0.0, min(1.0, (t - ov_start) / dur))

    # Sin handles: fade a/desde negro repartido sobre [ts, cut] y [cut, te]
    if role == "from":
        d = cut - ts
        if d <= EPS or t <= ts:
            return 1.0
        if t >= cut:
            return 0.0
        return max(0.0, min(1.0, (cut - t) / d))
    else:
        d = te - cut
        if d <= EPS or t >= te:
            return 1.0
        if t <= cut:
            return 0.0
        return max(0.0, min(1.0, (t - cut) / d))


def eval_audio_factor(plan: dict, role: str, t: float) -> float:
    """Factor multiplicativo de ganancia [0..1] para Crossfade."""
    ts = plan["t_start"]
    te = plan["t_end"]
    cut = plan["cut"]
    if t < ts - EPS or t > te + EPS:
        return 1.0

    if plan["has_overlap"]:
        ov_start = plan["ov_start"]
        ov_end = plan["ov_end"]
        dur = ov_end - ov_start
        if dur <= EPS:
            return 1.0
        if t <= ov_start:
            return 1.0 if role == "from" else 0.0
        if t >= ov_end:
            return 0.0 if role == "from" else 1.0
        p = max(0.0, min(1.0, (t - ov_start) / dur))
        return (1.0 - p) if role == "from" else p

    # Sin handles: fade out hasta el corte y fade in desde el corte
    if role == "from":
        d = cut - ts
        if d <= EPS or t <= ts:
            return 1.0
        if t >= cut:
            return 0.0
        return max(0.0, min(1.0, (cut - t) / d))
    else:
        d = te - cut
        if d <= EPS or t >= te:
            return 1.0
        if t <= cut:
            return 0.0
        return max(0.0, min(1.0, (t - cut) / d))


def extended_clip_window(clip, left_plan: Optional[dict], right_plan: Optional[dict], is_image: bool = False):
    """Devuelve (ext_start, ext_in, ext_out, ext_end) extendiendo solo con handles reales."""
    base_start = max(0.0, float(clip.timeline_start))
    base_in = float(clip.source_in)
    base_out = float(clip.source_out)
    base_dur = max(0.0, base_out - base_in)
    base_end = base_start + base_dur

    ext_left = float(left_plan["ov_left"]) if (left_plan and left_plan["has_overlap"]) else 0.0
    ext_right = float(right_plan["ov_right"]) if (right_plan and right_plan["has_overlap"]) else 0.0

    ext_start = max(0.0, base_start - ext_left)
    actual_left = base_start - ext_start
    ext_end = base_end + ext_right

    if is_image:
        ext_in = 0.0
        ext_out = ext_end - ext_start
    else:
        ext_in = max(0.0, base_in - actual_left)
        ext_out = base_out + ext_right

    return ext_start, ext_in, ext_out, ext_end
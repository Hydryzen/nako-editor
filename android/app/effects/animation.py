"""Motor genérico de animación para propiedades de Nako."""

import math


ANIMATION_TYPES = (
    "pulse",
    "oscillation",
    "vibration",
    "keyframes",
)


def _number(value, default=0.0):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _clamp(value, minimum, maximum):
    return max(minimum, min(maximum, value))


def _keyframe_value(keyframes, time_seconds, interpolation="linear"):
    points = []

    for point in keyframes:
        if not isinstance(point, dict):
            continue

        time = _number(point.get("time"), -1.0)
        value = _number(point.get("value"), None)

        if time >= 0.0 and value is not None:
            points.append((time, value))

    if not points:
        return None

    points.sort(key=lambda point: point[0])

    if time_seconds <= points[0][0]:
        return points[0][1]

    if time_seconds >= points[-1][0]:
        return points[-1][1]

    for (t1, v1), (t2, v2) in zip(points, points[1:]):
        if t1 <= time_seconds <= t2:
            if t2 <= t1:
                return v2

            progress = (time_seconds - t1) / (t2 - t1)

            if interpolation == "smooth":
                progress = progress * progress * (3.0 - 2.0 * progress)
            elif interpolation == "hold":
                progress = 0.0

            return v1 + (v2 - v1) * progress

    return points[-1][1]
def evaluate_value(
    base_value,
    animation,
    time_seconds,
    minimum,
    maximum,
):

    base = _number(base_value)
    minimum = _number(minimum)
    maximum = _number(maximum, minimum)

    if maximum < minimum:
        minimum, maximum = maximum, minimum

    base = _clamp(base, minimum, maximum)

    if not isinstance(animation, dict):
        return base

    if not animation.get("enabled", False):
        return base

    animation_type = animation.get("type", "")
    time_seconds = max(0.0, _number(time_seconds))

    if animation_type == "keyframes":
        value = _keyframe_value(
            animation.get("keyframes", []),
            time_seconds,
            animation.get("interpolation", "linear"),
        )
        if value is None:
            return base
        return _clamp(value, minimum, maximum)

    if animation_type not in ANIMATION_TYPES:
        return base

    speed = max(0.0, _number(animation.get("speed"), 1.0))
    amplitude = max(0.0, _number(animation.get("amplitude"), 0.5))
    phase = _number(animation.get("phase"), 0.0)

    angle = (2.0 * math.pi * speed * time_seconds)
    angle += math.radians(phase)

    if animation_type == "pulse":
        wave = 0.5 - 0.5 * math.cos(angle)

    elif animation_type == "oscillation":
        wave = math.sin(angle)

    elif animation_type == "vibration":
        wave = math.sin(angle * 8.0)

    else:
        return base

    parameter_range = maximum - minimum
    offset = wave * amplitude * parameter_range

    return _clamp(base + offset, minimum, maximum)
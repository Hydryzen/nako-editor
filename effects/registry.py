"""Registro global de efectos.

Para añadir un efecto basta con un `register(EffectDef(...))`: la interfaz, la
persistencia, la preview y la exportación lo toman de aquí. `build(values)`
devuelve las operaciones de imagen (ver effects.ops) o [] si es neutro.
"""
from effects.ops import (
    Blur, EdgeCrop, Lut, Matrix, Sharpen,
    Vignette, Zoom, ChromaticAberration
)
import math
from dataclasses import dataclass
from typing import Callable, Tuple

from effects.ops import Blur, EdgeCrop, Lut, Matrix, Sharpen, Vignette, Zoom

FILTER_CATEGORY = "Filtros"
CATEGORIES = ("Ajustes", FILTER_CATEGORY, "Visuales", "Recorte y zoom")


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    minimum: float
    maximum: float
    default: float
    step: float = 1.0


@dataclass(frozen=True)
class EffectDef:
    id: str
    name: str
    category: str
    params: Tuple[Param, ...]
    build: Callable[[dict], list]


_REGISTRY = {}


def register(effect: EffectDef):
    if effect.id in _REGISTRY:
        raise ValueError(f"Efecto duplicado: {effect.id}")
    _REGISTRY[effect.id] = effect
    return effect


def get_effect(effect_id):
    return _REGISTRY.get(effect_id)


def all_effects():
    return list(_REGISTRY.values())


# ---------------------------------------------------------------- curvas y matrices

def _same_lut(curve, expr):
    return Lut((curve,) * 3, (expr,) * 3)


def brightness_op(amount):            # -1..1
    offset = round(amount * 128.0, 6)
    return _same_lut(lambda x: x + offset, f"val+({offset:.6f})")


def contrast_op(amount):              # -1..1
    k = round(1.0 + amount, 6)
    return _same_lut(lambda x: (x - 127.5) * k + 127.5, f"(val-127.5)*{k:.6f}+127.5")


def gamma_op(gamma):                  # > 0
    inv = round(1.0 / gamma, 6)
    return _same_lut(lambda x: (x / 255.0) ** inv * 255.0, f"pow(val/255,{inv:.6f})*255")


def temperature_op(amount):           # -1 (frío) .. 1 (cálido)
    gains = [round(g, 6) for g in (1.0 + 0.20 * amount, 1.0 + 0.04 * amount, 1.0 - 0.20 * amount)]
    return Lut(
        tuple((lambda x, g=g: x * g) for g in gains),
        tuple(f"val*{g:.6f}" for g in gains),
    )


def saturation_matrix(s):
    r, g, b = 0.213, 0.715, 0.072
    return [
        [r + (1 - r) * s, g - g * s, b - b * s],
        [r - r * s, g + (1 - g) * s, b - b * s],
        [r - r * s, g - g * s, b + (1 - b) * s],
    ]


def hue_matrix(degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    r, g, b = 0.213, 0.715, 0.072
    return [
        [r + c * (1 - r) - s * r, g - c * g - s * g, b - c * b + s * (1 - b)],
        [r - c * r + s * 0.143, g + c * (1 - g) + s * 0.140, b - c * b - s * 0.283],
        [r - c * r - s * (1 - r), g - c * g + s * g, b + c * (1 - b) + s * b],
    ]


SEPIA = [[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]]


def _blend(matrix, amount):
    return Matrix([
        [(1 - amount) * (i == j) + amount * matrix[i][j] for j in range(3)]
        for i in range(3)
    ])


# ------------------------------------------------------------------------- ajustes

def _slider(key, label, build, minimum=-100, maximum=100, default=0):
    def ops(values):
        value = values["value"]
        return [] if abs(value - default) < 1e-6 else [build(value)]

    register(EffectDef(key, label, "Ajustes",
                       (Param("value", label, minimum, maximum, default),), ops))


_slider("brightness", "Brillo", lambda v: brightness_op(v / 100.0))
_slider("contrast", "Contraste", lambda v: contrast_op(v / 100.0))
_slider("saturation", "Saturación", lambda v: Matrix(saturation_matrix(v / 100.0)),
        minimum=0, maximum=200, default=100)
_slider("gamma", "Gamma", lambda v: gamma_op(v / 100.0), minimum=30, maximum=300, default=100)
_slider("temperature", "Temperatura", lambda v: temperature_op(v / 100.0))
_slider("hue", "Matiz", lambda v: Matrix(hue_matrix(v)), minimum=-180, maximum=180)
_slider("sharpness", "Nitidez", lambda v: Sharpen(v * 0.015))


# ------------------------------------------------------------------------- filtros

def _preset(key, name, ops_at):
    """Filtro = combinación de operaciones básicas, graduada por 'intensidad'."""
    def ops(values):
        k = values["intensity"] / 100.0
        return [] if k <= 0 else ops_at(k)

    register(EffectDef(key, name, FILTER_CATEGORY,
                       (Param("intensity", "Intensidad", 0, 100, 100),), ops))


_preset("black_white", "Blanco y negro",
        lambda k: [Matrix(saturation_matrix(1.0 - k))])
_preset("sepia", "Sepia", lambda k: [_blend(SEPIA, k)])
_preset("vintage", "Vintage",
        lambda k: [_blend(SEPIA, 0.45 * k), contrast_op(-0.15 * k), brightness_op(0.05 * k)])
_preset("cinematic", "Cinemático",
        lambda k: [contrast_op(0.18 * k), Matrix(saturation_matrix(1.0 - 0.18 * k)),
                   temperature_op(-0.20 * k)])
_preset("warm", "Colores cálidos", lambda k: [temperature_op(0.70 * k)])
_preset("cool", "Colores fríos", lambda k: [temperature_op(-0.70 * k)])
_preset("high_contrast", "Alto contraste",
        lambda k: [contrast_op(0.45 * k), Matrix(saturation_matrix(1.0 + 0.10 * k))])


# ------------------------------------------------------------------ visuales

def _visual(key, name, default, build):
    def ops(values):
        value = values["value"]
        return [] if value <= 0 else [build(value / 100.0)]

    register(EffectDef(key, name, "Visuales",
                       (Param("value", "Intensidad", 0, 100, default),), ops))


_visual("blur", "Desenfoque gaussiano", 20, lambda k: Blur(30.0 * k))
_visual("vignette", "Viñeta", 45, lambda k: Vignette(k * math.pi / 2))
_visual("grayscale", "Escala de grises", 100, lambda k: Matrix(saturation_matrix(1.0 - k)))
_visual("chromatic_aberration", "Aberración cromática", 30, lambda k: ChromaticAberration(round(k * 20)))

# ------------------------------------------------------------- recorte y zoom

register(EffectDef(
    "zoom", "Zoom", "Recorte y zoom",
    (Param("value", "Zoom (%)", 100, 400, 130),),
    lambda v: [] if v["value"] <= 100 else [Zoom(v["value"] / 100.0)],
))

_SIDES = ("left", "top", "right", "bottom")

register(EffectDef(
    "crop", "Recorte visual", "Recorte y zoom",
    tuple(Param(key, label, 0, 45, 10) for key, label in
          zip(_SIDES, ("Izquierda (%)", "Arriba (%)", "Derecha (%)", "Abajo (%)"))),
    lambda v: [EdgeCrop(*(v[k] / 100.0 for k in _SIDES))] if any(v[k] > 0 for k in _SIDES) else [],
))

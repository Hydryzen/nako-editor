"""Instancias de efectos de un clip.

`clip.effects` es una lista de diccionarios JSON; el orden de la lista es el
orden de aplicación:

    {"id": str, "type": str, "enabled": bool, "params": {clave: número}}

Las funciones que modifican sustituyen la lista completa en lugar de mutarla.
Los tipos desconocidos (proyectos de otra versión) se conservan y se ignoran.
"""

import copy
import math
import uuid

import cv2
import numpy as np

from effects.registry import FILTER_CATEGORY, get_effect


def sanitize_effects(data) -> list:
    """Descarta entradas corruptas sin perder efectos desconocidos."""
    if not isinstance(data, list):
        return []
    result = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            continue
        item = copy.deepcopy(item)
        if not isinstance(item.get("id"), str):
            item["id"] = str(uuid.uuid4())
        item["enabled"] = bool(item.get("enabled", True))
        if not isinstance(item.get("params"), dict):
            item["params"] = {}
        result.append(item)
    return result


def new_instance(effect_id: str) -> dict:
    definition = get_effect(effect_id)
    if definition is None:
        raise KeyError(effect_id)
    return {
        "id": str(uuid.uuid4()),
        "type": effect_id,
        "enabled": True,
        "params": {p.key: p.default for p in definition.params},
    }


def param_values(instance: dict) -> dict:
    """Valores completos y dentro de rango (lo ausente o inválido = por defecto)."""
    definition = get_effect(instance.get("type"))
    if definition is None:
        return {}
    stored = instance.get("params") or {}
    values = {}
    for p in definition.params:
        try:
            value = float(stored.get(p.key, p.default))
        except (TypeError, ValueError):
            value = p.default
        if not math.isfinite(value):
            value = p.default
        values[p.key] = max(p.minimum, min(p.maximum, value))
    return values


def find_effect(clip, instance_id):
    return next((e for e in clip.effects if e.get("id") == instance_id), None)


def add_effect(clip, effect_id: str) -> dict:
    """Añade el efecto. Si ya está, lo devuelve; un filtro sustituye al anterior."""
    definition = get_effect(effect_id)
    existing = next((e for e in clip.effects if e.get("type") == effect_id), None)
    if existing is not None:
        set_enabled(clip, existing["id"], True)
        return find_effect(clip, existing["id"])
    instance = new_instance(effect_id)
    effects = list(clip.effects)
    if definition.category == FILTER_CATEGORY:
        for index, other in enumerate(effects):
            old = get_effect(other.get("type"))
            if old is not None and old.category == FILTER_CATEGORY:
                effects[index] = instance
                break
        else:
            effects.append(instance)
    else:
        effects.append(instance)
    clip.effects = effects
    return instance


def _replace(clip, instance_id, **changes):
    clip.effects = [
        {**e, **changes} if e.get("id") == instance_id else e for e in clip.effects
    ]


def set_param(clip, instance_id, key, value):
    instance = find_effect(clip, instance_id)
    if instance is not None:
        _replace(clip, instance_id, params={**instance["params"], key: value})


def set_enabled(clip, instance_id, enabled: bool):
    _replace(clip, instance_id, enabled=bool(enabled))


def reset_effect(clip, instance_id):
    instance = find_effect(clip, instance_id)
    definition = get_effect(instance["type"]) if instance else None
    if definition is not None:
        _replace(clip, instance_id, params={p.key: p.default for p in definition.params})


def remove_effect(clip, instance_id):
    clip.effects = [e for e in clip.effects if e.get("id") != instance_id]


def move_effect(clip, instance_id, delta: int):
    effects = list(clip.effects)
    index = next((i for i, e in enumerate(effects) if e.get("id") == instance_id), None)
    if index is None:
        return
    target = max(0, min(len(effects) - 1, index + delta))
    effects.insert(target, effects.pop(index))
    clip.effects = effects


def active_ops(effects) -> list:
    """Operaciones de imagen a ejecutar, en orden. Lo neutro no aparece."""
    ops = []
    for instance in effects or []:
        if not instance.get("enabled", True):
            continue
        definition = get_effect(instance.get("type"))
        if definition is not None:
            ops.extend(definition.build(param_values(instance)))
    return ops


def signature(effects) -> str:
    """Cambia solo cuando cambia el resultado visual (para la caché de preview)."""
    return repr([
        (e.get("type"), sorted(param_values(e).items()))
        for e in effects or []
        if e.get("enabled", True) and get_effect(e.get("type")) is not None
    ])


def apply_ops(rgba: np.ndarray, ops) -> np.ndarray:
    """Aplica las operaciones a una imagen RGBA (alto, ancho, 4) sin modificarla."""
    if not ops:
        return rgba
    # Los canales de color se trabajan aparte y solo se unen al alfa cuando hace falta.
    rgb = alpha = None

    def join():
        nonlocal rgba, rgb
        if rgb is not None:
            merged = cv2.cvtColor(rgb, cv2.COLOR_RGB2RGBA)
            cv2.mixChannels([alpha], [merged], [3, 3])
            rgba, rgb = merged, None

    for op in ops:
        if getattr(op, "rgba", False):               # geometría: incluye el alfa
            join()
            rgba = op.apply(rgba)
            continue
        if rgb is None:
            rgb, alpha = cv2.cvtColor(rgba, cv2.COLOR_RGBA2RGB), rgba
        rgb = op.apply(rgb)
    join()
    return rgba


def makes_transparent(effects) -> bool:
    """True si algún efecto deja zonas transparentes en el clip."""
    return any(getattr(op, "transparent", False) for op in active_ops(effects))


def ffmpeg_filters(effects, tag: str) -> list:
    """Filtros equivalentes; `tag` hace únicas las etiquetas internas del grafo."""
    filters = []
    for index, op in enumerate(active_ops(effects)):
        filters.extend(op.ffmpeg(f"{tag}e{index}"))
    return filters

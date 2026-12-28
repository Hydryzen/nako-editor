"""Puente entre QImage y las operaciones de efectos, con caché por capa."""

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from effects.ops import Sharpen
from effects.stack import active_ops, apply_ops, signature


def process_qimage(image: QImage, ops) -> QImage:
    if image.format() != QImage.Format.Format_RGBA8888:
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    data = np.frombuffer(image.constBits(), dtype=np.uint8, count=stride * height)
    rgba = data.reshape(height, stride)[:, : width * 4].reshape(height, width, 4)
    out = apply_ops(rgba, ops)
    return QImage(out.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


class EffectCache:
    """Reprocesa una capa solo si cambió su fotograma o sus parámetros."""

    def __init__(self):
        self._entries = {}

    def clear(self):
        self._entries.clear()

    def retain(self, keys):
        self._entries = {k: v for k, v in self._entries.items() if k in keys}

    def apply(self, key, image: QImage, effects, draw_size) -> QImage:
        ops = active_ops(effects)
        if not ops:
            self._entries.pop(key, None)
            return image
        # La nitidez depende del tamaño del píxel: se calcula al tamaño final, como al exportar.
        size = draw_size if any(isinstance(op, Sharpen) for op in ops) else None
        tag = (image.cacheKey(), signature(effects), size)
        entry = self._entries.get(key)
        if entry is not None and entry[0] == tag:
            return entry[1]
        source = image
        if size is not None and (image.width(), image.height()) != size:
            source = image.scaled(size[0], size[1], Qt.AspectRatioMode.IgnoreAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)
        result = process_qimage(source, ops)
        self._entries[key] = (tag, result)
        return result

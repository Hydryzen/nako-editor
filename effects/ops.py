"""Operaciones de imagen. Cada una sabe previsualizarse y exportarse.

Preview (numpy/OpenCV) y exportación (FFmpeg) parten de los mismos números, así
que un efecto nuevo que combine estas operaciones no necesita código aparte.
Todas trabajan sobre RGB de 8 bits y respetan el canal alfa.
"""

import cv2
import numpy as np


class Lut:
    """Curva por canal. `curve(c, x)` usa x en 0..255; `expr` es su gemela lutrgb."""

    def __init__(self, curves, exprs):
        x = np.arange(256, dtype=np.float64)
        table = [np.floor(np.clip(curve(x), 0, 255) + 0.5) for curve in curves]
        self.table = np.stack(table, axis=1).astype(np.uint8).reshape(256, 1, 3)
        self.exprs = exprs

    def apply(self, rgb):
        return cv2.LUT(rgb, self.table)

    def ffmpeg(self, _tag):
        parts = [f"{ch}='floor(clip({e},0,255)+0.5)'" for ch, e in zip("rgb", self.exprs)]
        return ["lutrgb=" + ":".join(parts)]


class Matrix:
    """Mezcla de canales 3x3 (colorchannelmixer admite coeficientes en [-2, 2])."""

    def __init__(self, matrix):
        self.matrix = np.clip(np.asarray(matrix, dtype=np.float64), -2.0, 2.0)

    def apply(self, rgb):
        return cv2.transform(rgb, self.matrix.astype(np.float32))

    def ffmpeg(self, _tag):
        names = [a + b for a in "rgb" for b in "rgb"]
        values = self.matrix.flatten()
        return ["colorchannelmixer=" + ":".join(f"{n}={v:.6f}" for n, v in zip(names, values))]


class Sharpen:
    """Máscara de enfoque 5x5 sobre la luminancia; amount < 0 suaviza."""

    def __init__(self, amount):
        self.amount = float(amount)

    def apply(self, rgb):
        # Enteros de OpenCV (GaussianBlur 5x5 = kernel binomial): mucho más rápido que float.
        luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        blur = cv2.GaussianBlur(luma, (5, 5), 0, borderType=cv2.BORDER_REPLICATE)
        delta = cv2.addWeighted(luma, self.amount, blur, -self.amount, 0, dtype=cv2.CV_16S)
        return cv2.add(rgb, cv2.merge((delta, delta, delta)), dtype=cv2.CV_8U)

    def ffmpeg(self, tag):
        # unsharp no trabaja en RGBA: se enfoca una copia en YUV y se recupera el alfa.
        return [
            f"split[{tag}c][{tag}a];"
            f"[{tag}a]format=rgba,alphaextract[{tag}m];"
            f"[{tag}c]format=yuv444p,unsharp=5:5:{self.amount:.6f}:5:5:0,format=rgba[{tag}s];"
            f"[{tag}s][{tag}m]alphamerge"
        ]

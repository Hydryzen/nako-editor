"""Operaciones de imagen. Cada una sabe previsualizarse y exportarse.

Preview (numpy/OpenCV) y exportación (FFmpeg) parten de los mismos números, así
que un efecto nuevo que combine estas operaciones no necesita código aparte.
Todas trabajan sobre RGB de 8 bits y respetan el canal alfa.
"""

from functools import lru_cache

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

    pixel_size = True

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


class Blur:
    """Desenfoque gaussiano; sigma en píxeles del clip ya escalado."""

    pixel_size = True

    def __init__(self, sigma):
        self.sigma = float(sigma)

    def apply(self, rgb):
        return cv2.GaussianBlur(rgb, (0, 0), self.sigma, borderType=cv2.BORDER_REPLICATE)

    def ffmpeg(self, _tag):
        # planes=7: el canal alfa queda intacto.
        return [f"format=gbrap,gblur=sigma={self.sigma:.6f}:steps=4:planes=7,format=rgba"]


@lru_cache(maxsize=4)
def _vignette_mask(width, height, angle):
    """La máscara solo depende del tamaño y del ángulo: no se recalcula por fotograma."""
    y, x = np.ogrid[:height, :width]
    distance = np.hypot(x - width / 2.0, y - height / 2.0) / np.hypot(width / 2.0, height / 2.0)
    factor = np.where(distance <= 1.0, np.cos(angle * distance) ** 4, 0.0).astype(np.float32)
    return cv2.merge((factor, factor, factor))


class Vignette:
    """Misma fórmula que el filtro vignette: cos(ángulo * distancia)^4."""

    pixel_size = True

    def __init__(self, angle):
        self.angle = float(angle)

    def apply(self, rgb):
        height, width = rgb.shape[:2]
        factor = _vignette_mask(width, height, self.angle)
        # astype trunca, como FFmpeg sin dithering.
        return cv2.multiply(rgb, factor, dtype=cv2.CV_32F).astype(np.uint8)

    def ffmpeg(self, tag):
        return [
            f"split[{tag}c][{tag}a];"
            f"[{tag}a]format=rgba,alphaextract[{tag}m];"
            f"[{tag}c]format=rgb24,vignette=angle={self.angle:.6f}:dither=0,format=rgba[{tag}v];"
            f"[{tag}v][{tag}m]alphamerge"
        ]


class EdgeCrop:
    """Recorte visual: vuelve transparentes los bordes sin mover ni escalar el clip."""

    rgba = True            # recibe y devuelve los cuatro canales
    pixel_size = True
    transparent = True     # el clip deja de tapar lo que tiene debajo

    def __init__(self, left, top, right, bottom):
        self.sides = tuple(round(float(v), 6) for v in (left, top, right, bottom))

    def apply(self, rgba):
        height, width = rgba.shape[:2]
        left, top, right, bottom = self.sides
        l, r = int(width * left + 0.5), int(width * right + 0.5)
        t, b = int(height * top + 0.5), int(height * bottom + 0.5)
        out = rgba.copy()
        out[:, :l] = 0
        out[:, width - r:] = 0
        out[:t] = 0
        out[height - b:] = 0
        return out

    def ffmpeg(self, _tag):
        left, top, right, bottom = self.sides
        # (x, y, ancho, alto); en drawbox un 0 significa "todo", así que se omiten.
        boxes = (
            (left, "0", "0", f"floor(iw*{left}+0.5)", "ih"),
            (top, "0", "0", "iw", f"floor(ih*{top}+0.5)"),
            (right, f"iw-floor(iw*{right}+0.5)", "0", f"floor(iw*{right}+0.5)", "ih"),
            (bottom, "0", f"ih-floor(ih*{bottom}+0.5)", "iw", f"floor(ih*{bottom}+0.5)"),
        )
        return [
            f"drawbox=x='{x}':y='{y}':w='{w}':h='{h}':color=black@0:t=fill:replace=1"
            for amount, x, y, w, h in boxes if amount > 0
        ]


class Zoom:
    """Amplía el contenido desde el centro sin cambiar el tamaño del clip."""

    rgba = True

    def __init__(self, factor):
        self.factor = round(float(factor), 6)

    def apply(self, rgba):
        height, width = rgba.shape[:2]
        big = (int(width * self.factor + 0.5), int(height * self.factor + 0.5))
        scaled = cv2.resize(rgba, big, interpolation=cv2.INTER_LINEAR)
        x, y = (big[0] - width) // 2, (big[1] - height) // 2
        return np.ascontiguousarray(scaled[y:y + height, x:x + width])

    def ffmpeg(self, _tag):
        z = self.factor
        return [
            f"scale=w='floor(iw*{z}+0.5)':h='floor(ih*{z}+0.5)':flags=bilinear,"
            f"crop=w='floor(iw/{z}+0.5)':h='floor(ih/{z}+0.5)'"
        ]

class ChromaticAberration:
    pixel_size = True

    def __init__(self, offset):
        self.offset = int(offset)

    def apply(self, rgb):
        h, w = rgb.shape[:2]
        out = rgb.copy()
        d = min(self.offset, w - 1)

        if d > 0:
            # Rojo hacia la derecha
            out[:, d:, 0] = rgb[:, :-d, 0]
            out[:, :d, 0] = rgb[:, :1, 0]

            # Azul hacia la izquierda
            out[:, :-d, 2] = rgb[:, d:, 2]
            out[:, -d:, 2] = rgb[:, -1:, 2]

        return out

    def ffmpeg(self, _tag):
        return [
            f"format=gbrap,"
            f"rgbashift=rh={self.offset}:bh={-self.offset}:edge=smear,"
            f"format=rgba"
        ]
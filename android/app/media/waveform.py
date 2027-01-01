from runtime_paths import ffmpeg_path
import os
import subprocess
import threading
from typing import List, Tuple, Optional

import numpy as np
from PySide6.QtCore import QObject, Signal, QRunnable, QThreadPool


# ────────────────────────────────────────────────────────────
# Cache: path -> (peaks_list, duration_seconds)
# ────────────────────────────────────────────────────────────
_peaks_cache: dict = {}
PEAK_BLOCK = 16          # muestras por pico intermedio (2 ms a 8 kHz)
_loading: set = set()


class _WaveformSignaler(QObject):
    ready = Signal(str)


# Instancia global. Emite `ready(path)` cuando una extracción termina.
signaler = _WaveformSignaler()


def _extract_raw_peaks(path: str, target_buckets: int = 2000) -> Tuple[List[float], float]:
    """Extrae los picos de la onda del audio. Devuelve (peaks, duración_s)."""
    if not os.path.exists(path):
        return [], 0.0

    cmd = [
        ffmpeg_path(), '-i', path,
        '-vn',                 # sin video
        '-ac', '1',            # mono
        '-ar', '8000',         # 8kHz es suficiente para visualizar
        '-f', 's16le',         # PCM raw signed 16-bit little-endian
        '-hide_banner',
        '-loglevel', 'error',
        'pipe:1'
    ]
    # El PCM se lee por trozos y solo se guarda el pico de cada bloque: la memoria
    # casi no depende de la duración del archivo.
    blocks: List[np.ndarray] = []
    num_samples = 0
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return [], 0.0
    watchdog = threading.Timer(600, proc.kill)
    watchdog.start()
    try:
        with proc:
            while True:
                data = proc.stdout.read(PEAK_BLOCK * 2 * 4096)
                if len(data) < 2:
                    break
                chunk = np.abs(np.frombuffer(data, dtype=np.int16, count=len(data) // 2)
                               .astype(np.int32))
                num_samples += len(chunk)
                blocks.append(np.maximum.reduceat(
                    chunk, np.arange(0, len(chunk), PEAK_BLOCK)).astype(np.uint16))
    finally:
        watchdog.cancel()

    if not num_samples:
        return [], 0.0
    duration = num_samples / 8000.0

    fine = np.concatenate(blocks)
    buckets = min(target_buckets, len(fine))
    edges = np.arange(buckets) * len(fine) // buckets
    peaks: List[float] = (np.maximum.reduceat(fine, edges) / 32768.0).tolist()

    # Normalizar audios bajos para que se vean
    if peaks:
        max_peak = max(peaks)
        if 0 < max_peak < 0.5:
            scale = 0.9 / max_peak
            peaks = [min(1.0, p * scale) for p in peaks]

    return peaks, duration


class _Extractor(QRunnable):
    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.setAutoDelete(True)

    def run(self):
        try:
            peaks, duration = _extract_raw_peaks(self.path)
            _peaks_cache[self.path] = (peaks, duration)
        finally:
            _loading.discard(self.path)
        signaler.ready.emit(self.path)


def request_extract(path: str):
    """Lanza extracción en background. No hace nada si ya está o está cargando."""
    if path in _peaks_cache or path in _loading:
        return
    _loading.add(path)
    QThreadPool.globalInstance().start(_Extractor(path))


def is_ready(path: str) -> bool:
    return path in _peaks_cache


def _resample(peaks: List[float], num_samples: int) -> List[float]:
    if not peaks:
        return [0.0] * num_samples
    if len(peaks) == num_samples:
        return peaks

    if len(peaks) < num_samples:
        result = []
        for i in range(num_samples):
            idx = i * (len(peaks) - 1) / max(1, num_samples - 1)
            i0 = int(idx)
            i1 = min(len(peaks) - 1, i0 + 1)
            frac = idx - i0
            result.append(peaks[i0] * (1 - frac) + peaks[i1] * frac)
        return result

    result = []
    ratio = len(peaks) / num_samples
    for i in range(num_samples):
        start = int(i * ratio)
        end = max(start + 1, int((i + 1) * ratio))
        chunk = peaks[start:end]
        result.append(max(chunk) if chunk else 0.0)
    return result


def get_peaks(
    path: str,
    num_buckets: int = 200,
    source_in: float = 0.0,
    source_out: Optional[float] = None,
) -> List[float]:
    """Picos para el rango [source_in, source_out] del archivo."""
    if path not in _peaks_cache:
        return [0.0] * num_buckets

    all_peaks, duration = _peaks_cache[path]
    if not all_peaks or duration <= 0:
        return [0.0] * num_buckets

    if source_out is None:
        source_out = duration

    start_idx = max(0, int(source_in / duration * len(all_peaks)))
    end_idx = min(len(all_peaks), int(source_out / duration * len(all_peaks)))

    if end_idx <= start_idx:
        return [0.0] * num_buckets

    sliced = all_peaks[start_idx:end_idx]
    return _resample(sliced, num_buckets)
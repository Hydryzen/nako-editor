from runtime_paths import ffmpeg_path
import os
import subprocess
import array
from typing import List, Tuple, Optional

from PySide6.QtCore import QObject, Signal, QRunnable, QThreadPool


# ────────────────────────────────────────────────────────────
# Cache: path -> (peaks_list, duration_seconds)
# ────────────────────────────────────────────────────────────
_peaks_cache: dict = {}
_loading: set = set()


class _WaveformSignaler(QObject):
    ready = Signal(str)


# Instancia global. Emite `ready(path)` cuando una extracción termina.
signaler = _WaveformSignaler()


def _extract_raw_peaks(path: str, target_buckets: int = 2000) -> Tuple[List[float], float]:
    """Extrae los picos de la onda del audio. Devuelve (peaks, duración_s)."""
    if not os.path.exists(path):
        return [], 0.0

    try:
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
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
        data = proc.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return [], 0.0

    if not data or len(data) < 2:
        return [], 0.0

    num_samples = len(data) // 2
    samples_bytes = data[:num_samples * 2]
    duration = num_samples / 8000.0

    peaks: List[float] = []

    # Intento rápido con numpy si está disponible
    try:
        import numpy as np
        arr = np.frombuffer(samples_bytes, dtype=np.int16)
        if len(arr) == 0:
            return [], 0.0
        bucket_size = max(1, len(arr) // target_buckets)
        trimmed_len = (len(arr) // bucket_size) * bucket_size
        if trimmed_len > 0:
            trimmed = arr[:trimmed_len].reshape(-1, bucket_size)
            peaks = (np.abs(trimmed).max(axis=1) / 32768.0).tolist()
    except ImportError:
        samples = array.array('h')
        samples.frombytes(samples_bytes)
        bucket_size = max(1, num_samples // target_buckets)
        for i in range(0, num_samples, bucket_size):
            chunk = samples[i:i + bucket_size]
            if not chunk:
                break
            peak = max(abs(s) for s in chunk) / 32768.0
            peaks.append(peak)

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
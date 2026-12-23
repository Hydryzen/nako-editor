from dataclasses import dataclass, asdict, field, fields
from typing import List, Optional
import json


def _filter_dataclass_fields(cls, data: dict) -> dict:
    valid = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in valid}


# ────────────────────────────────────────────────────────────
# Dataclasses
# ────────────────────────────────────────────────────────────
@dataclass
class Clip:
    id: str
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    track: int = 0                              # NEW: video lane (0 = default)
    transition_after: Optional[dict] = None
    audio_detached: bool = False

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in


@dataclass
class AudioClip:
    id: str
    source_clip_id: str
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    volume: float = 1.0
    muted: bool = False
    track: Optional[int] = None

    @property
    def duration(self) -> float:
        return self.source_out - self.source_in


@dataclass
class Project:
    version: str = "1.0"
    resolution: tuple = (1920, 1080)
    fps: int = 30
    clips: List[Clip] = field(default_factory=list)
    audio_clips: List[AudioClip] = field(default_factory=list)
    num_audio_tracks: int = 1

    def save(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, path: str):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        clips = []
        for c in data.get("clips", []):
            filtered = _filter_dataclass_fields(Clip, c)
            try:
                clips.append(Clip(**filtered))
            except TypeError as e:
                print(f"[Project.load] clip inválido, ignorado: {e}")

        audio_clips = []
        for a in data.get("audio_clips", []):
            filtered = _filter_dataclass_fields(AudioClip, a)
            try:
                audio_clips.append(AudioClip(**filtered))
            except TypeError as e:
                print(f"[Project.load] audio inválido, ignorado: {e}")

        return cls(
            version=data.get("version", "1.0"),
            resolution=tuple(data.get("resolution", (1920, 1080))),
            fps=data.get("fps", 30),
            clips=clips,
            audio_clips=audio_clips,
            num_audio_tracks=data.get("num_audio_tracks", 1),
        )


# ────────────────────────────────────────────────────────────

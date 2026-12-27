from dataclasses import dataclass, asdict, field, fields
from typing import List, Optional
import json
import uuid


def _filter_dataclass_fields(cls, data: dict) -> dict:
    valid = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in valid}


def _track_int(item) -> int:
    t = getattr(item, "track", 0)
    return 0 if t is None else max(0, int(t))


# Dataclasses
@dataclass
class Clip:
    id: str
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    track: int = 0
    transition_after: Optional[dict] = None  # legado; migrado a Project.transitions al cargar
    audio_detached: bool = False
    volume: float = 1.0
    muted: bool = False
    # Transformación visual dentro del lienzo
    x: float = 0.0
    y: float = 0.0
    width: Optional[float] = None
    height: Optional[float] = None
    rotation: float = 0.0
    opacity: float = 1.0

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
class Transition:
    id: str
    type: str              # ver transitions.timing.VIDEO_TRANSITIONS; audio: "crossfade"
    media_type: str        # "video" | "audio"
    from_clip_id: str
    to_clip_id: str
    timeline_start: float
    duration: float
    params: dict = field(default_factory=dict)
    lead: Optional[float] = None   # segundos antes del corte


@dataclass
class Project:
    version: str = "1.0"
    resolution: tuple = (1920, 1080)
    fps: int = 30
    clips: List[Clip] = field(default_factory=list)
    audio_clips: List[AudioClip] = field(default_factory=list)
    transitions: List[Transition] = field(default_factory=list)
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

        transitions = []
        for t in data.get("transitions", []):
            if not isinstance(t, dict):
                continue
            filtered = _filter_dataclass_fields(Transition, t)
            if filtered.get("params") is None:
                filtered["params"] = {}
            try:
                tr = Transition(**filtered)
                # Proyectos ya migrados como cross_dissolve: recuperar el fundido a negro.
                if tr.type == "cross_dissolve" and (tr.params or {}).get("migrated_from") == "fade":
                    tr.type = "fade"
                if tr.duration > 0:
                    transitions.append(tr)
            except TypeError as e:
                print(f"[Project.load] transición inválida, ignorada: {e}")

        # Migración única desde Clip.transition_after -> Project.transitions
        existing_pairs = {
            (tr.media_type, tr.from_clip_id, tr.to_clip_id)
            for tr in transitions
        }
        for clip in clips:
            legacy = getattr(clip, "transition_after", None)
            if not isinstance(legacy, dict):
                continue
            try:
                d = float(legacy.get("duration", 0.5) or 0.0)
            except (TypeError, ValueError):
                d = 0.0
            if d <= 0:
                clip.transition_after = None
                continue

            clip_dur = float(clip.duration)
            clip_end = max(0.0, float(clip.timeline_start)) + clip_dur
            clip_track = _track_int(clip)

            neighbor = None
            for other in clips:
                if other.id == clip.id or _track_int(other) != clip_track:
                    continue
                if abs(max(0.0, float(other.timeline_start)) - clip_end) <= 0.05:
                    neighbor = other
                    break

            if neighbor is not None:
                pair_key = ("video", clip.id, neighbor.id)
                if pair_key not in existing_pairs:
                    # El "fade" antiguo duraba d a cada lado: a negro y desde negro.
                    left = min(d, clip_dur)
                    right = min(d, float(neighbor.duration))
                    if left + right > 0:
                        transitions.append(
                            Transition(
                                id=str(uuid.uuid4()),
                                type="fade",
                                media_type="video",
                                from_clip_id=clip.id,
                                to_clip_id=neighbor.id,
                                timeline_start=clip_end - left,
                                duration=left + right,
                                params={"migrated_from": str(legacy.get("type", "fade"))},
                                lead=left,
                            )
                        )
                        existing_pairs.add(pair_key)
                clip.transition_after = None

        return cls(
            version=data.get("version", "1.0"),
            resolution=tuple(data.get("resolution", (1920, 1080))),
            fps=data.get("fps", 30),
            clips=clips,
            audio_clips=audio_clips,
            transitions=transitions,
            num_audio_tracks=data.get("num_audio_tracks", 1),
        )
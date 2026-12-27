import copy
import uuid
from typing import Optional
from project.models import Clip, AudioClip


EPS = 1e-6


def overlaps(start_a: float, end_a: float, start_b: float, end_b: float) -> bool:
    return start_a < end_b - EPS and start_b < end_a - EPS


def _clip_track(clip) -> int:
    track = getattr(clip, "track", 0)
    return 0 if track is None else max(0, int(track))


def _track_intervals(items, track_index: int, track_fn, exclude_ids=None) -> list[tuple[float, float]]:
    excluded = set(exclude_ids) if exclude_ids else set()
    intervals = [
        (float(it.timeline_start), float(it.timeline_start + it.duration))
        for it in items
        if track_fn(it) == track_index and it.id not in excluded and it.duration > EPS
    ]
    intervals.sort(key=lambda pair: (pair[0], pair[1]))
    return intervals


def has_overlap(intervals: list[tuple[float, float]], start: float, duration: float) -> bool:
    end = start + duration
    return any(overlaps(start, end, b, e) for b, e in intervals)


def free_start(intervals: list[tuple[float, float]], start: float, duration: float) -> float:
    target = max(0.0, float(start))
    if duration <= 0.0:
        return target
    best = None
    lo = 0.0
    for begin, end in sorted(intervals) + [(float("inf"), float("inf"))]:
        if begin - lo >= duration - EPS:
            candidate = max(lo, min(target, begin - duration))
            if best is None or abs(candidate - target) < abs(best - target):
                best = candidate
        lo = max(lo, end)
    return 0.0 if best is None else max(0.0, best)


def same_track_bounds(
    intervals: list[tuple[float, float]],
    ref_start: float,
    duration: float,
) -> tuple[float, float]:
    prev_end = max((e for _b, e in intervals if e <= ref_start + EPS), default=0.0)
    next_start = min((b for b, _e in intervals if b >= ref_start + duration - EPS), default=float("inf"))
    max_start = (next_start - duration) if next_start != float("inf") else float("inf")
    return max(0.0, prev_end), max(0.0, max_start) if max_start != float("inf") else float("inf")


def resolve_move_start(
    intervals: list[tuple[float, float]],
    target_start: float,
    duration: float,
    ref_start: Optional[float] = None,
) -> float:
    target = max(0.0, float(target_start))
    if duration <= 0.0:
        return target

    if ref_start is not None and not has_overlap(intervals, ref_start, duration):
        lo, hi = same_track_bounds(intervals, ref_start, duration)
        return max(lo, min(hi, target))

    if not has_overlap(intervals, target, duration):
        return target
    return free_start(intervals, target, duration)


class TimelineEditing:

    def __init__(self, project):
        self.project = project

    def split_clip(self, clip: Clip, sec: float):
        duration = clip.duration
        offset = sec - clip.timeline_start

        if duration <= 0 or offset <= 0.001 or duration - offset <= 0.001:
            return None

        source_split = (
            clip.source_in
            + (clip.source_out - clip.source_in) * (offset / duration)
        )

        original_transition = clip.transition_after

        right = copy.copy(clip)
        right.id = str(uuid.uuid4())
        right.timeline_start = sec
        right.source_in = source_split
        right.source_out = clip.source_out
        right.transition_after = original_transition

        clip.source_out = source_split
        clip.transition_after = None

        index = self.project.clips.index(clip)
        self.project.clips.insert(index + 1, right)

        return right

    def split_audio(self, audio: AudioClip, sec: float):
        try:
            index = self.project.audio_clips.index(audio)
        except ValueError:
            return None

        duration = audio.duration
        offset = sec - audio.timeline_start

        if duration <= 0 or offset <= 0.001 or duration - offset <= 0.001:
            return None

        source_split = (
            audio.source_in
            + (audio.source_out - audio.source_in) * (offset / duration)
        )
        if not (audio.source_in < source_split < audio.source_out):
            return None

        right = copy.copy(audio)
        right.id = str(uuid.uuid4())
        right.timeline_start = sec
        right.source_in = source_split
        right.source_out = audio.source_out

        audio.source_out = source_split

        self.project.audio_clips.insert(index + 1, right)

        return right

    def delete_selected(self, clip_ids, audio_ids, detach_ids):
        if clip_ids:
            self.project.clips = [
                clip for clip in self.project.clips
                if clip.id not in clip_ids
            ]

        if audio_ids:
            self.project.audio_clips = [
                audio for audio in self.project.audio_clips
                if audio.id not in audio_ids
            ]

        for clip in self.project.clips:
            if clip.id in detach_ids:
                clip.audio_detached = True

    def find_free_audio_lane(self, start: float, end: float) -> int:
        lane_count = max(
            1, int(getattr(self.project, "num_audio_tracks", 1))
        )

        lane = 0
        while lane < 100:
            occupied = any(
                (audio.track if audio.track is not None else 0) == lane
                and not (
                    audio.timeline_start + audio.duration <= start
                    or audio.timeline_start >= end
                )
                for audio in self.project.audio_clips
            )

            if not occupied:
                return lane

            lane += 1

        return lane_count

    def separate_audio(self, clip: Clip):
        if clip.audio_detached:
            return None

        end = clip.timeline_start + clip.duration
        lane = self.find_free_audio_lane(clip.timeline_start, end)

        lane_count = max(
            1, int(getattr(self.project, "num_audio_tracks", 1))
        )
        if lane >= lane_count:
            self.project.num_audio_tracks = lane + 1

        audio = AudioClip(
            id=str(uuid.uuid4()),
            source_clip_id=clip.id,
            source=clip.source,
            timeline_start=clip.timeline_start,
            source_in=clip.source_in,
            source_out=clip.source_out,
            volume=1.0,
            muted=False,
            track=lane,
        )

        self.project.audio_clips.append(audio)
        clip.audio_detached = True

        return audio

    def magnetize_track(self, track_index: int = 0, dragged_clip_id=None):
        clips = [
            clip for clip in self.project.clips
            if _clip_track(clip) == track_index
        ]

        if not clips:
            return

        dragged = next(
            (clip for clip in clips if clip.id == dragged_clip_id),
            None,
        )

        others = sorted(
            (clip for clip in clips if clip is not dragged),
            key=lambda clip: clip.timeline_start,
        )

        if dragged is not None:
            position = len(others)

            for index, other in enumerate(others):
                if dragged.timeline_start < (
                    other.timeline_start + other.duration * 0.5
                ):
                    position = index
                    break

            ordered = others[:position] + [dragged] + others[position:]
        else:
            ordered = others

        cursor = 0.0
        for clip in ordered:
            clip.timeline_start = cursor
            cursor += clip.duration

    def clip_intervals(self, track_index: int, exclude_ids=None) -> list[tuple[float, float]]:
        return _track_intervals(self.project.clips, track_index, _clip_track, exclude_ids)

    def audio_intervals(self, track_index: int, exclude_ids=None) -> list[tuple[float, float]]:
        return _track_intervals(self.project.audio_clips, track_index, _clip_track, exclude_ids)

    def can_place_audio(
        self,
        audio: AudioClip,
        track_index: int,
        start: float,
        ref_start: Optional[float] = None,
        tol: float = 1e-4,
    ) -> bool:
        intervals = self.audio_intervals(track_index, exclude_ids={audio.id})
        resolved = resolve_move_start(
            intervals, start, audio.duration, ref_start=ref_start
        )
        return abs(resolved - max(0.0, start)) <= tol

    def _intervals_for(self, item, track_index: int, exclude_ids=None) -> list[tuple[float, float]]:
        if isinstance(item, AudioClip):
            return self.audio_intervals(track_index, exclude_ids=exclude_ids)
        return self.clip_intervals(track_index, exclude_ids=exclude_ids)

    def trim_bounds(
        self,
        clip: Clip,
        orig_start: Optional[float] = None,
        orig_end: Optional[float] = None,
    ) -> tuple[float, float]:
        start_ref = clip.timeline_start if orig_start is None else orig_start
        end_ref = (clip.timeline_start + clip.duration) if orig_end is None else orig_end
        intervals = self._intervals_for(clip, _clip_track(clip), exclude_ids={clip.id})
        prev_end = max((e for _b, e in intervals if e <= start_ref + EPS), default=0.0)
        next_start = min((b for b, _e in intervals if b >= end_ref - EPS), default=float("inf"))
        return prev_end, next_start

    def trim_clip(
        self,
        clip: Clip,
        edge: str,
        delta: float,
        orig_start: float,
        orig_in: float,
        orig_out: float,
        min_duration: float = 0.1,
        max_source_out: Optional[float] = None,
    ) -> tuple[float, float, float]:
        orig_dur = orig_out - orig_in
        orig_end = orig_start + orig_dur
        prev_end, next_start = self.trim_bounds(clip, orig_start, orig_end)

        if edge == "left":
            min_delta = max(-orig_in, prev_end - orig_start)
            max_delta = max(0.0, orig_dur - min_duration)
            d = max(min_delta, min(max_delta, delta))
            new_start = orig_start + d
            new_in = orig_in + d
            new_out = orig_out
        else:
            min_delta = -max(0.0, orig_dur - min_duration)
            max_extend_track = (next_start - orig_end) if next_start != float("inf") else float("inf")
            max_extend_media = (max_source_out - orig_out) if max_source_out is not None else float("inf")
            max_delta = max(0.0, min(max_extend_track, max_extend_media))
            d = max(min_delta, min(max_delta, delta))
            new_start = orig_start
            new_in = orig_in
            new_out = orig_out + d

        clip.timeline_start = new_start
        clip.source_in = new_in
        clip.source_out = new_out
        return new_start, new_in, new_out

    def insert_clip(
        self,
        clip: Clip,
        track_index: Optional[int] = None,
        allow_shift: bool = True,
    ) -> bool:
        if clip.duration <= EPS:
            return False
        track = _clip_track(clip) if track_index is None else max(0, int(track_index))
        intervals = self.clip_intervals(track, exclude_ids={clip.id})
        req_start = max(0.0, float(clip.timeline_start))
        if not allow_shift:
            if clip.timeline_start < -EPS or has_overlap(intervals, req_start, clip.duration):
                return False
            valid_start = req_start
        else:
            valid_start = free_start(intervals, req_start, clip.duration)

        clip.timeline_start = valid_start
        clip.track = track
        if clip not in self.project.clips:
            self.project.clips.append(clip)
        return True

    def move_clip(
        self,
        clip: Clip,
        target_start: float,
        target_track: Optional[int] = None,
        ref_start: Optional[float] = None,
        exclude_ids=None,
    ) -> float:
        orig_track = _clip_track(clip)
        track = orig_track if target_track is None else max(0, int(target_track))
        ex = set(exclude_ids) if exclude_ids else set()
        ex.add(clip.id)
        intervals = self._intervals_for(clip, track, exclude_ids=ex)
        ref = (
            clip.timeline_start
            if (ref_start is None and track == orig_track)
            else (ref_start if track == orig_track else None)
        )
        valid_start = resolve_move_start(intervals, target_start, clip.duration, ref_start=ref)
        clip.timeline_start = valid_start
        clip.track = track
        return valid_start

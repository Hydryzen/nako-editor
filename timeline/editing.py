import copy
import uuid
from typing import Optional
from project.models import Clip, AudioClip, Transition


EPS = 1e-6
CUT_TOL = 0.05
MIN_TRANSITION_DURATION = 0.05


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
        for tr in getattr(self.project, "transitions", []):
            if tr.media_type == "video" and tr.from_clip_id == clip.id:
                tr.from_clip_id = right.id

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
        for tr in getattr(self.project, "transitions", []):
            if tr.media_type == "audio" and tr.from_clip_id == audio.id:
                tr.from_clip_id = right.id

        return right

    def delete_selected(self, clip_ids, audio_ids, detach_ids, transition_ids=None):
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

        if transition_ids:
            self.delete_transitions(transition_ids)

        self.sync_transitions()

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
        self.sync_transitions()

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
        self.sync_transitions()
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
        sync: bool = True,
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
        if sync:
            self.sync_transitions()
        return valid_start

    # ------------------------------------------------------------ transiciones

    def _media_items(self, media_type: str):
        return self.project.audio_clips if media_type == "audio" else self.project.clips

    def _find_media_item(self, item_id: str, media_type: str):
        for item in self._media_items(media_type):
            if item.id == item_id:
                return item
        return None

    def find_cut_pair(
        self,
        media_type: str,
        track_index: int,
        time_sec: float,
        max_distance: float = 0.5,
        tol: float = CUT_TOL,
    ):
        items = [
            it for it in self._media_items(media_type)
            if _clip_track(it) == track_index and it.duration > EPS
        ]
        items.sort(key=lambda it: (float(it.timeline_start), float(it.timeline_start + it.duration)))
        best = None
        for i in range(len(items) - 1):
            left = items[i]
            right = items[i + 1]
            cut = float(left.timeline_start) + float(left.duration)
            if abs(float(right.timeline_start) - cut) > tol:
                continue
            dist = abs(cut - time_sec)
            if dist <= max_distance and (best is None or dist < best[0]):
                best = (dist, left, right, cut)
        if best is None:
            return None
        return best[1], best[2], best[3]

    def transition_handle_limits(self, from_clip, to_clip, max_out_fn=None) -> tuple[float, Optional[float]]:
        left_handle = max(0.0, float(to_clip.source_in))
        if max_out_fn is None:
            right_handle = None
        else:
            max_out = max_out_fn(from_clip)
            right_handle = None if max_out is None else max(0.0, float(max_out) - float(from_clip.source_out))
        return left_handle, right_handle

    def _transition_cut_bounds(self, from_clip, to_clip, exclude_id: Optional[str] = None, media_type: str = "video"):
        left_dur = max(0.0, float(from_clip.duration))
        right_dur = max(0.0, float(to_clip.duration))
        cut = float(from_clip.timeline_start) + left_dur
        min_start = max(0.0, float(from_clip.timeline_start))
        max_end = float(to_clip.timeline_start) + right_dur

        track = _clip_track(from_clip)
        for other in getattr(self.project, "transitions", []):
            if other.id == exclude_id or other.media_type != media_type:
                continue
            o_from = self._find_media_item(other.from_clip_id, other.media_type)
            if o_from is None or _clip_track(o_from) != track:
                continue
            o_start = float(other.timeline_start)
            o_end = o_start + float(other.duration)
            if o_end <= cut + EPS:
                min_start = max(min_start, o_end)
            elif o_start >= cut - EPS:
                max_end = min(max_end, o_start)
        return min_start, max_end, cut

    def add_transition(
        self,
        media_type: str,
        from_clip_id: str,
        to_clip_id: str,
        trans_type: Optional[str] = None,
        duration: float = 1.0,
        params: Optional[dict] = None,
        tol: float = CUT_TOL,
    ) -> Optional[Transition]:
        if media_type not in ("video", "audio"):
            return None
        from_clip = self._find_media_item(from_clip_id, media_type)
        to_clip = self._find_media_item(to_clip_id, media_type)
        if from_clip is None or to_clip is None or from_clip.id == to_clip.id:
            return None
        if _clip_track(from_clip) != _clip_track(to_clip):
            return None
        cut = float(from_clip.timeline_start) + float(from_clip.duration)
        if abs(float(to_clip.timeline_start) - cut) > tol:
            return None

        if not hasattr(self.project, "transitions") or self.project.transitions is None:
            self.project.transitions = []

        existing = next(
            (
                tr for tr in self.project.transitions
                if tr.media_type == media_type
                and tr.from_clip_id == from_clip_id
                and tr.to_clip_id == to_clip_id
            ),
            None,
        )
        exclude_id = existing.id if existing is not None else None
        min_start, max_end, cut = self._transition_cut_bounds(
            from_clip, to_clip, exclude_id=exclude_id, media_type=media_type
        )
        avail_left = max(0.0, cut - min_start)
        avail_right = max(0.0, max_end - cut)
        max_total = avail_left + avail_right
        if max_total <= EPS:
            return None

        req_d = max(MIN_TRANSITION_DURATION, float(duration or 1.0))
        eff_d = min(req_d, max_total)
        left = min(eff_d * 0.5, avail_left)
        right = min(eff_d - left, avail_right)
        if left + right < eff_d:
            left = min(eff_d - right, avail_left)
        start = cut - left
        total_d = left + right

        eff_type = trans_type or ("crossfade" if media_type == "audio" else "cross_dissolve")
        if existing is not None:
            existing.type = eff_type
            existing.timeline_start = start
            existing.duration = total_d
            if params is not None:
                existing.params = dict(params)
            if media_type == "video":
                from_clip.transition_after = None
            return existing

        tr = Transition(
            id=str(uuid.uuid4()),
            type=eff_type,
            media_type=media_type,
            from_clip_id=from_clip_id,
            to_clip_id=to_clip_id,
            timeline_start=start,
            duration=total_d,
            params=dict(params) if params else {},
        )
        self.project.transitions.append(tr)
        if media_type == "video":
            from_clip.transition_after = None
        return tr

    def resize_transition(
        self,
        transition: Transition,
        edge: str,
        delta: float,
        orig_start: float,
        orig_duration: float,
        min_duration: float = MIN_TRANSITION_DURATION,
    ) -> tuple[float, float]:
        from_clip = self._find_media_item(transition.from_clip_id, transition.media_type)
        to_clip = self._find_media_item(transition.to_clip_id, transition.media_type)
        if from_clip is None or to_clip is None:
            return transition.timeline_start, transition.duration

        min_start, max_end, cut = self._transition_cut_bounds(
            from_clip, to_clip, exclude_id=transition.id, media_type=transition.media_type
        )
        max_total = max(EPS, max_end - min_start)
        min_eff = min(min_duration, max_total)
        orig_end = orig_start + orig_duration

        if edge == "left":
            max_start = min(cut, orig_end - min_eff)
            low_start = min(min_start, max_start)
            new_start = max(low_start, min(max_start, orig_start + delta))
            new_end = max(cut, orig_end)
            new_end = min(max_end, new_end)
        else:
            new_start = max(min_start, min(cut, orig_start))
            min_end = max(cut, new_start + min_eff)
            high_end = max(max_end, min_end)
            new_end = max(min_end, min(high_end, orig_end + delta))

        transition.timeline_start = new_start
        transition.duration = max(EPS, new_end - new_start)
        return transition.timeline_start, transition.duration

    def delete_transitions(self, transition_ids):
        if not transition_ids:
            return
        ids = set(transition_ids)
        self.project.transitions = [
            tr for tr in getattr(self.project, "transitions", [])
            if tr.id not in ids
        ]

    def sync_transitions(self, tol: float = CUT_TOL):
        transitions = list(getattr(self.project, "transitions", []) or [])
        if not transitions:
            return
        kept = []
        seen_pairs = set()
        for tr in transitions:
            if tr.media_type not in ("video", "audio") or tr.duration <= EPS:
                continue
            from_clip = self._find_media_item(tr.from_clip_id, tr.media_type)
            to_clip = self._find_media_item(tr.to_clip_id, tr.media_type)
            if from_clip is None or to_clip is None:
                continue
            if _clip_track(from_clip) != _clip_track(to_clip):
                continue
            cut = float(from_clip.timeline_start) + float(from_clip.duration)
            if abs(float(to_clip.timeline_start) - cut) > tol:
                continue
            pair_key = (tr.media_type, tr.from_clip_id, tr.to_clip_id)
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            min_start = max(0.0, float(from_clip.timeline_start))
            max_end = float(to_clip.timeline_start) + float(to_clip.duration)
            avail_left = max(0.0, cut - min_start)
            avail_right = max(0.0, max_end - cut)
            if avail_left + avail_right <= EPS:
                continue

            cur_left = max(0.0, cut - float(tr.timeline_start))
            cur_right = max(0.0, float(tr.timeline_start) + float(tr.duration) - cut)
            new_left = min(cur_left, avail_left)
            new_right = min(cur_right, avail_right)
            if new_left + new_right < MIN_TRANSITION_DURATION and (avail_left + avail_right) >= MIN_TRANSITION_DURATION:
                need = MIN_TRANSITION_DURATION - (new_left + new_right)
                add_l = min(need * 0.5, avail_left - new_left)
                add_r = min(need - add_l, avail_right - new_right)
                new_left += add_l
                new_right += add_r
            tr.timeline_start = cut - new_left
            tr.duration = max(EPS, new_left + new_right)
            kept.append(tr)
        self.project.transitions = kept

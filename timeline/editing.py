import copy
import uuid
from project.models import Clip, AudioClip


def _clip_track(clip) -> int:
    track = getattr(clip, "track", 0)
    return 0 if track is None else max(0, int(track))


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
        duration = audio.duration
        offset = sec - audio.timeline_start

        if duration <= 0 or offset <= 0.001 or duration - offset <= 0.001:
            return None

        source_split = (
            audio.source_in
            + (audio.source_out - audio.source_in) * (offset / duration)
        )

        right = copy.copy(audio)
        right.id = str(uuid.uuid4())
        right.timeline_start = sec
        right.source_in = source_split
        right.source_out = audio.source_out

        audio.source_out = source_split

        index = self.project.audio_clips.index(audio)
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

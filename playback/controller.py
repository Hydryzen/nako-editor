from PySide6.QtCore import QObject, QUrl, QTimer, QElapsedTimer
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QVideoSink
import os

from numpy import clip

from wcwidth import clip
from media.media import is_image_file


class PlaybackController(QObject):
    def __init__(
        self,
        parent,
        preview,
        get_project,
        get_timeline,
        on_time_changed,
        on_playing_changed,
    ):
        super().__init__(parent)

        self.get_project = get_project
        self.get_timeline = get_timeline
        self.on_time_changed = on_time_changed
        self.on_playing_changed = on_playing_changed

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)

        self._active_clip = None
        self._active_clips = []
        self._pending_seek = None
        self._loading_source = False

        # Image playback
        self._image_playing = False
        self._image_paused = False
        self._image_start = 0.0
        self._image_end = 0.0
        self._image_elapsed = 0.0

        self._image_clock = QElapsedTimer()

        self._image_timer = QTimer(self)
        self._image_timer.setInterval(30)
        self._image_timer.timeout.connect(
            self._update_image_playback
        )

        # Gap playback
        self._gap_playing = False
        self._gap_paused = False
        self._gap_start = 0.0
        self._gap_end = 0.0
        self._gap_elapsed = 0.0

        self._gap_clock = QElapsedTimer()
        self._gap_timer = QTimer(self)
        self._gap_timer.setInterval(30)
        self._gap_timer.timeout.connect(self._update_gap_playback)

        self._master_volume = 0.8
        self.audio_output.setVolume(self._master_volume)

        self.player.setAudioOutput(self.audio_output)
        self.preview = preview
        self.video_sink = QVideoSink(self)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(
            self._on_video_frame_changed
        )

        self.player.positionChanged.connect(self._on_position_changed)

        self.player.playbackStateChanged.connect(self._on_playback_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(
            lambda err, msg: print(f"PLAYER ERROR {err}: {msg}")
        )

    @property
    def is_playing(self):
        return (
            self._gap_playing
            or self._image_playing
            or self.player.playbackState()
            == QMediaPlayer.PlaybackState.PlayingState
        )

    def set_volume(self, value):
        self._master_volume = max(0.0, min(1.0, value / 100.0))
        self._apply_clip_volume(self._active_clip)

    def _apply_clip_volume(self, clip):
        if clip is None:
            self.audio_output.setVolume(self._master_volume)
            return

        if getattr(clip, "muted", False):
            volume = 0.0
        else:
            clip_volume = getattr(clip, "volume", 1.0)
            volume = self._master_volume * clip_volume

        self.audio_output.setVolume(
            max(0.0, min(1.0, volume))
        )

    def _on_video_frame_changed(self, frame):
        if not frame.isValid():
            return

        if (
            self._image_playing
            or self._image_paused
            or self._gap_playing
            or self._gap_paused
        ):
            return

        clip = self._active_clip
        if clip is None or is_image_file(clip.source):
            return

        qimg = frame.toImage()
        if qimg.isNull():
            return

        if qimg.format() != QImage.Format.Format_RGBA8888:
            qimg = qimg.convertToFormat(QImage.Format.Format_RGBA8888)

        active = self._active_clips if self._active_clips else [clip]
        self.preview.show_video_frame(qimg, clip, active_clips=active)

    def stop(self):
        self._image_timer.stop()
        self._image_playing = False
        self._image_paused = False
        self._image_elapsed = 0.0

        self._gap_timer.stop()
        self._gap_playing = False
        self._gap_paused = False
        self._gap_elapsed = 0.0

        self._active_clip = None
        self._active_clips = []
        self._pending_seek = None
        self._loading_source = False

        self.player.stop()
        self.preview.clear_frame()
        self.on_playing_changed(False)

    def _start_gap_playback(self, start, end, autoplay=True):
        self._image_timer.stop()
        self._image_playing = False
        self._image_paused = False
        self._image_elapsed = 0.0

        self._gap_timer.stop()
        self._gap_start = start
        self._gap_end = end
        self._gap_elapsed = 0.0
        self._gap_playing = autoplay
        self._gap_paused = not autoplay

        self._pending_seek = None
        self._loading_source = False
        self._active_clip = None
        self._active_clips = []

        self.player.stop()
        self.preview.clear_frame()
        self.preview.update()

        timeline = self.get_timeline()
        timeline.cursor_x = start * timeline.pps
        timeline.refresh_cursor()
        self.on_time_changed(start, timeline.total_duration())

        if autoplay:
            self._gap_clock.start()
            self._gap_timer.start()

        self.on_playing_changed(autoplay)

    def _update_gap_playback(self):
        if not self._gap_playing:
            return

        elapsed = (
            self._gap_elapsed
            + self._gap_clock.elapsed() / 1000.0
        )

        current_time = self._gap_start + elapsed

        if current_time >= self._gap_end:
            self._gap_timer.stop()
            self._gap_playing = False
            self._gap_paused = False

            timeline = self.get_timeline()
            timeline.cursor_x = self._gap_end * timeline.pps
            timeline.refresh_cursor()
            self.on_time_changed(self._gap_end, timeline.total_duration())

            self.preview_clip_at(self._gap_end, autoplay=True)
            return

        timeline = self.get_timeline()

        timeline.cursor_x = current_time * timeline.pps
        timeline.refresh_cursor()

        self.on_time_changed(
            current_time,
            timeline.total_duration()
        )

    def _get_active_clips(self, project, timeline_time):
        active = [
            c for c in project.clips
            if c.timeline_start <= timeline_time < c.timeline_start + c.duration
        ]
        return sorted(
            active,
            key=lambda c: (
                0 if getattr(c, "track", None) is None else getattr(c, "track", 0),
                c.timeline_start,
            ),
        )

    def _get_next_image_boundary(self, project, active_clips, timeline_time):
        candidates = [
            c.timeline_start + c.duration
            for c in active_clips
            if c.timeline_start + c.duration > timeline_time
        ]
        for c in project.clips:
            if c.timeline_start > timeline_time:
                candidates.append(c.timeline_start)

        if not candidates:
            return timeline_time
        return min(candidates)

    def _start_image_playback(self, clips, timeline_time, end_time=None):
        if not isinstance(clips, list):
            clips = [clips] if clips is not None else []
        if not clips:
            return

        self.player.stop()

        self._gap_timer.stop()
        self._gap_playing = False
        self._gap_paused = False
        self._gap_elapsed = 0.0

        if end_time is None:
            end_time = min(c.timeline_start + c.duration for c in clips)

        self._image_start = timeline_time
        self._image_end = max(timeline_time, end_time)
        self._image_elapsed = 0.0

        self._active_clips = list(clips)
        self._active_clip = clips[-1]
        self._image_paused = False
        self._image_playing = True

        self._apply_clip_volume(self._active_clip)
        self.preview.show_image_layers(self._active_clips)

        self._image_clock.start()
        self._image_timer.start()

        self.on_playing_changed(True)

    def _update_image_playback(self):
        if not self._image_playing:
            return

        elapsed = (
            self._image_elapsed
            + self._image_clock.elapsed() / 1000.0
        )

        current_time = self._image_start + elapsed

        if current_time >= self._image_end:
            self._image_timer.stop()
            self._image_playing = False
            self._image_paused = False

            timeline = self.get_timeline()
            end_time = self._image_end
            timeline.cursor_x = end_time * timeline.pps
            timeline.refresh_cursor()
            self.on_time_changed(
                end_time,
                timeline.total_duration()
            )

            self.preview_clip_at(end_time, autoplay=True)
            return

        timeline = self.get_timeline()

        timeline.cursor_x = current_time * timeline.pps
        timeline.refresh_cursor()

        self.on_time_changed(
            current_time,
            timeline.total_duration()
        )

    def preview_clip_at(self, timeline_time, autoplay=False):
        project = self.get_project()
        active_clips = self._get_active_clips(project, timeline_time)

        if active_clips and all(is_image_file(c.source) for c in active_clips):
            self._pending_seek = None
            self._loading_source = False

            if autoplay:
                next_boundary = self._get_next_image_boundary(
                    project,
                    active_clips,
                    timeline_time,
                )
                self._start_image_playback(
                    active_clips,
                    timeline_time,
                    end_time=next_boundary,
                )
            else:
                if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                    self.player.pause()

                self._image_timer.stop()
                self._image_playing = False
                self._image_paused = False
                self._image_elapsed = 0.0

                self._gap_timer.stop()
                self._gap_playing = False
                self._gap_paused = False
                self._gap_elapsed = 0.0

                self._active_clips = list(active_clips)
                self._active_clip = active_clips[-1]
                self.preview.show_image_layers(self._active_clips)
            return

        if active_clips:
            clip = next(
                (c for c in active_clips if not is_image_file(c.source)),
                active_clips[0],
            )

            # Video clip (composed with all active image layers)
            self._image_timer.stop()
            self._image_playing = False
            self._image_paused = False

            self._gap_timer.stop()
            self._gap_playing = False
            self._gap_paused = False
            self._gap_elapsed = 0.0

            prev_active_ids = [getattr(c, "id", id(c)) for c in self._active_clips]
            new_active_ids = [getattr(c, "id", id(c)) for c in active_clips]
            layers_changed = prev_active_ids != new_active_ids

            prev_clip = self._active_clip
            self._active_clip = clip
            self._active_clips = list(active_clips)
            self._apply_clip_volume(clip)

            local_time = (
                clip.source_in
                + timeline_time
                - clip.timeline_start
            )

            video_key = self.preview._clip_key(clip)

            if not autoplay:
                need_decode = (
                    prev_clip is not clip
                    or self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
                    or video_key not in self.preview._video_frames
                )
                if need_decode:
                    self.preview.show_layers(
                        self._active_clips,
                        decode_times={video_key: local_time},
                    )
                elif layers_changed:
                    self.preview.show_layers(self._active_clips)
            elif prev_clip is None or (
                prev_clip is not clip
                and is_image_file(prev_clip.source)
            ):
                self.preview.show_layers(self._active_clips)

            current_src = os.path.normcase(
                os.path.normpath(
                    self.player.source().toLocalFile()
                )
            )

            target_src = os.path.normcase(
                os.path.normpath(clip.source)
            )

            if current_src != target_src:
                self._loading_source = True
                self._pending_seek = (
                    int(local_time * 1000),
                    autoplay,
                )

                self.player.setSource(
                    QUrl.fromLocalFile(clip.source)
                )

            elif self._loading_source:
                self._pending_seek = (
                    int(local_time * 1000),
                    autoplay,
                )

            else:
                self.player.setPosition(int(local_time * 1000))

                if autoplay:
                    self.player.play()

            return

        # No clip at the current timeline position.
        total = self.get_timeline().total_duration()

        if timeline_time < total:
            gap_end = min(
                (c.timeline_start for c in project.clips
                 if c.timeline_start > timeline_time),
                default=total,
            )
            self._start_gap_playback(timeline_time, gap_end, autoplay)
        else:
            self.stop()
            self.preview.clear_frame()
            self.preview.update()
            self.on_playing_changed(False)

    def toggle_play(self):
        project = self.get_project()

        if not project.clips:
            return

        # Pause during an image.
        if self._image_playing:
            self._image_elapsed += (
                self._image_clock.elapsed() / 1000.0
            )

            self._image_timer.stop()
            self._image_playing = False
            self._image_paused = True

            self.on_playing_changed(False)
            return

        # Resume during an image.
        if self._image_paused:
            self._image_clock.start()

            self._image_playing = True
            self._image_paused = False

            self._image_timer.start()
            self.on_playing_changed(True)
            return

        # Pause during a gap.
        if self._gap_playing:
            self._gap_elapsed += (
                self._gap_clock.elapsed() / 1000.0
            )

            self._gap_timer.stop()
            self._gap_playing = False
            self._gap_paused = True

            self.on_playing_changed(False)
            return

        # Resume during a gap.
        if self._gap_paused:
            self._gap_start += self._gap_elapsed
            self._gap_elapsed = 0.0

            self._gap_clock.start()
            self._gap_playing = True
            self._gap_paused = False

            self._gap_timer.start()
            self.on_playing_changed(True)
            return

        if self.is_playing:
            self.player.pause()
        else:
            timeline = self.get_timeline()
            sec = timeline.cursor_x / timeline.pps
            self.preview_clip_at(sec, autoplay=True)

    def seek_relative(self, delta):
        timeline = self.get_timeline()
        total = timeline.total_duration()

        sec = timeline.cursor_x / timeline.pps
        sec = max(0.0, min(total, sec + delta))

        was_playing = self.is_playing

        timeline.cursor_x = sec * timeline.pps
        timeline.refresh_cursor()

        self.preview_clip_at(sec, autoplay=was_playing)
        self.on_time_changed(sec, total)

    def _on_playback_state(self, state):
        playing = (
            state == QMediaPlayer.PlaybackState.PlayingState
        )

        # Do not let player.stop() override gap playback state.
        if (
            not self._gap_playing
            and not self._gap_paused
            and not self._image_playing
            and not self._image_paused
        ):
            self.on_playing_changed(playing)

    def _on_media_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._loading_source = False

            if self._pending_seek is not None:
                pos, autoplay = self._pending_seek
                self._pending_seek = None

                self.player.setPosition(pos)

                if autoplay:
                    self.player.play()

        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self._active_clip is not None:
                self._advance_to_next_clip()

    def _advance_to_next_clip(self):
        clip = self._active_clip

        if clip is None:
            return

        self._apply_clip_volume(clip)

        project = self.get_project()
        timeline = self.get_timeline()

        clip_end = clip.timeline_start + clip.duration

        timeline.cursor_x = clip_end * timeline.pps
        timeline.refresh_cursor()
        self.on_time_changed(clip_end, timeline.total_duration())

        self.preview_clip_at(clip_end, autoplay=True)

    def _on_position_changed(self, position_ms):
        if self._image_playing or self._image_paused:
            return
        if self._gap_playing or self._gap_paused:
            return
        if self._loading_source or self._pending_seek is not None:
            return

        clip = self._active_clip

        if clip is None:
            return

        position_sec = position_ms / 1000.0

        if position_sec >= clip.source_out - 0.02:
            self._advance_to_next_clip()
            return

        timeline = self.get_timeline()

        timeline_sec = (
            clip.timeline_start
            + position_sec
            - clip.source_in
        )

        timeline.cursor_x = timeline_sec * timeline.pps
        timeline.refresh_cursor()

        project = self.get_project()
        active_clips = self._get_active_clips(project, timeline_sec)
        if active_clips:
            prev_ids = [getattr(c, "id", id(c)) for c in self._active_clips]
            new_ids = [getattr(c, "id", id(c)) for c in active_clips]
            if new_ids != prev_ids:
                self._active_clips = list(active_clips)
                self.preview.show_layers(self._active_clips)

        self.on_time_changed(
            timeline_sec,
            timeline.total_duration()
        )
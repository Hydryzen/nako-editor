from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
import os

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
        self._pending_seek = None
        self._loading_source = False

        self.audio_output.setVolume(0.8)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(preview)

        self.player.positionChanged.connect(self._on_position_changed)
        self.player.playbackStateChanged.connect(self._on_playback_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(
            lambda err, msg: print(f"PLAYER ERROR {err}: {msg}")
        )

    @property
    def is_playing(self):
        return (
            self.player.playbackState()
            == QMediaPlayer.PlaybackState.PlayingState
        )

    def set_volume(self, value):
        self.audio_output.setVolume(value / 100.0)

    def stop(self):
        self._active_clip = None
        self._pending_seek = None
        self._loading_source = False
        self.player.stop()

    def preview_clip_at(self, timeline_time, autoplay=False):
        project = self.get_project()

        for clip in project.clips:
            clip_end = clip.timeline_start + clip.duration

            if clip.timeline_start <= timeline_time < clip_end:
                self._active_clip = clip
                local_time = (
                    clip.source_in
                    + timeline_time
                    - clip.timeline_start
                )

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

        self.stop()

    def toggle_play(self):
        project = self.get_project()

        if not project.clips:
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

        project = self.get_project()
        timeline = self.get_timeline()

        ordered = sorted(
            project.clips,
            key=lambda c: c.timeline_start
        )

        idx = next(
            (i for i, c in enumerate(ordered) if c.id == clip.id),
            -1
        )

        next_clip = (
            ordered[idx + 1]
            if 0 <= idx < len(ordered) - 1
            else None
        )

        if next_clip:
            timeline.cursor_x = (
                next_clip.timeline_start * timeline.pps
            )
            timeline.refresh_cursor()

            self.preview_clip_at(
                next_clip.timeline_start,
                autoplay=True
            )

        else:
            end = (
                clip.timeline_start + clip.duration
            ) * timeline.pps

            timeline.cursor_x = end
            timeline.refresh_cursor()

            self._active_clip = None
            self.player.stop()

            self.on_time_changed(
                end / timeline.pps,
                timeline.total_duration()
            )

    def _on_position_changed(self, position_ms):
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

        self.on_time_changed(
            timeline_sec,
            timeline.total_duration()
        )

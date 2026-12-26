"""Puente entre el editor y Nako Engine.

El motor decodifica, mezcla audio, lleva el reloj y sincroniza. Aquí solo se
le describe el timeline y se presentan sus fotogramas en el preview, que sigue
componiendo las capas (posición, tamaño, rotación y opacidad).
"""

from PySide6.QtCore import QCoreApplication, QElapsedTimer, QObject, QTimer
from PySide6.QtGui import QImage

from engine.native_audio import NakoAudioPlayer
from media.media import is_image_file

TICK_MS = 15
FRAME_TIMEOUT_MS = 5000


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

        self.preview = preview
        self.get_project = get_project
        self.get_timeline = get_timeline
        self.on_time_changed = on_time_changed
        self.on_playing_changed = on_playing_changed

        self.engine = NakoAudioPlayer()
        self._master_volume = 0.8
        self.engine.set_volume(self._master_volume)

        self._signature = None
        self._clip_indices = {}   # id del clip de vídeo -> índice en el motor
        self._has_audio = {}
        self._layer_ids = []
        self._pending = set()     # capas de vídeo que aún no entregan imagen
        self._pending_clock = QElapsedTimer()
        self._playing = False

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    # ------------------------------------------------------------ transporte

    @property
    def is_playing(self):
        return self._playing

    def toggle_play(self):
        if self._playing:
            self.engine.pause()
            self._set_playing(False)
            return

        timeline = self.get_timeline()
        total = timeline.total_duration()

        if total <= 0:
            return

        seconds = timeline.cursor_x / timeline.pps if timeline.pps else 0.0

        if seconds >= total - 0.01:
            seconds = 0.0

        self.preview_clip_at(seconds, autoplay=True)

    def preview_clip_at(self, timeline_time, autoplay=False):
        self._sync_timeline()
        self.engine.seek(max(0.0, timeline_time))

        if autoplay:
            self.engine.play()
        else:
            self.engine.pause()

        self._set_playing(autoplay)
        self._show(timeline_time, refresh=True)

        self._pending_clock.start()
        self._timer.start()

    def seek_relative(self, delta):
        timeline = self.get_timeline()
        total = timeline.total_duration()
        seconds = timeline.cursor_x / timeline.pps if timeline.pps else 0.0
        seconds = max(0.0, min(total, seconds + delta))

        self._move_cursor(seconds)
        self.preview_clip_at(seconds, autoplay=self._playing)

    def stop(self):
        self._timer.stop()
        self.engine.stop()
        self._pending.clear()
        self._layer_ids = []
        self.preview.clear_frame()
        self._set_playing(False)

    def set_volume(self, value):
        self._master_volume = max(0.0, min(1.0, value / 100.0))
        self.engine.set_volume(self._master_volume)

    def close(self):
        self._timer.stop()
        self.engine.close()

    # ---------------------------------------------------------------- timeline

    def _source_has_audio(self, path):
        if path not in self._has_audio:
            try:
                self._has_audio[path] = bool(self.engine.probe(path)["has_audio"])
            except RuntimeError:
                self._has_audio[path] = False
        return self._has_audio[path]

    def _sync_timeline(self):
        """Envía el timeline al motor solo cuando cambió."""
        project = self.get_project()
        clips = []
        indices = {}

        # Las imágenes las dibuja el preview; el motor solo recibe su duración.
        for clip in project.clips:
            if is_image_file(clip.source) or clip.duration <= 0:
                continue

            indices[self.preview._clip_key(clip)] = len(clips)
            volume = getattr(clip, "volume", 1.0)
            clips.append({
                "path": clip.source,
                "start": clip.timeline_start,
                "source_in": clip.source_in,
                "source_out": clip.source_out,
                "video": True,
                "audio": (
                    not getattr(clip, "audio_detached", False)
                    and self._source_has_audio(clip.source)
                ),
                "volume": 1.0 if volume is None else float(volume),
                "muted": bool(getattr(clip, "muted", False)),
            })

        for audio in project.audio_clips:
            if audio.duration <= 0:
                continue

            volume = getattr(audio, "volume", 1.0)
            clips.append({
                "path": audio.source,
                "start": audio.timeline_start,
                "source_in": audio.source_in,
                "source_out": audio.source_out,
                "audio": True,
                "volume": 1.0 if volume is None else float(volume),
                "muted": bool(getattr(audio, "muted", False)),
            })

        width, height = (int(v) for v in project.resolution)
        total = self.get_timeline().total_duration()
        signature = (width, height, total, repr(clips))

        if signature == self._signature:
            return

        if self._signature is None or self._signature[:2] != (width, height):
            self.engine.set_video_output(width, height)

        self.engine.set_clips(clips)
        self.engine.set_min_duration(total)
        self._clip_indices = indices
        self._signature = signature

    # ------------------------------------------------------------ presentación

    def _active_clips(self, timeline_time):
        active = [
            c for c in self.get_project().clips
            if c.timeline_start <= timeline_time < c.timeline_start + c.duration
        ]
        return sorted(
            active,
            key=lambda c: (getattr(c, "track", 0) or 0, c.timeline_start),
        )

    def _show(self, timeline_time, refresh=False):
        active = self._active_clips(timeline_time)
        keys = [self.preview._clip_key(c) for c in active]
        changed = refresh or keys != self._layer_ids
        video_keys = [k for k in keys if k in self._clip_indices]

        if refresh:
            self._pending = set(video_keys)
        elif changed:
            self._pending |= set(video_keys) - set(self._layer_ids)
        self._pending &= set(video_keys)
        self._layer_ids = keys

        frames = {}

        for key in video_keys:
            frame = self.engine.clip_frame(
                self._clip_indices[key],
                force=key not in self.preview._video_frames,
            )

            if frame is None:
                continue

            buffer, width, height = frame
            frames[key] = QImage(
                buffer, width, height, width * 4, QImage.Format.Format_RGBA8888
            ).copy()
            self._pending.discard(key)

        if not active:
            if changed:
                self.preview.clear_frame()
        elif changed or frames:
            self.preview.show_layers(active, video_frames=frames)

    def _move_cursor(self, seconds):
        timeline = self.get_timeline()
        timeline.cursor_x = seconds * timeline.pps
        timeline.refresh_cursor()
        self.on_time_changed(seconds, timeline.total_duration())

    def _tick(self):
        seconds = self.engine.position

        for error in self.engine.pop_errors():
            print(f"Nako Engine [{error['source_index']}]: {error['message']}")

        if self._playing:
            ended = self.engine.state == NakoAudioPlayer.ENDED
            self._move_cursor(seconds)

            if ended:
                # Se conserva en pantalla el último fotograma.
                self._timer.stop()
                self._set_playing(False)
            else:
                self._show(seconds)
            return

        self._show(seconds)

        if not self._pending or self._pending_clock.elapsed() > FRAME_TIMEOUT_MS:
            self._timer.stop()

    def _set_playing(self, playing):
        if playing != self._playing:
            self._playing = playing
            self.on_playing_changed(playing)

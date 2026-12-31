"""Puente entre el editor y Nako Engine.

El motor decodifica, mezcla audio, lleva el reloj y sincroniza. Aquí solo se
le describe el timeline y se presentan sus fotogramas en el preview, que sigue
componiendo las capas (posición, tamaño, rotación y opacidad).
"""

from PySide6.QtCore import QCoreApplication, QElapsedTimer, QObject, QTimer
from PySide6.QtGui import QImage

from effects.stack import has_animations
from engine.native_audio import NakoAudioPlayer
from media.media import is_image_file
from platform_support import IS_MOBILE, preview_size
from transitions.timing import (
    build_plans, combine_effects, eval_audio_factor, eval_video_effect, extended_clip_window,
)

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
        self._audio_clip_indices = {}
        self._video_clip_indices = {}
        self._audio_object_indices = {}
        self._last_clips = None
        self._last_meta = None
        self._bound_timeline = None
        self._clip_indices = {}   # id del clip de vídeo -> índice en el motor
        self._has_audio = {}
        self._layer_ids = []
        self._pending = set()     # capas de vídeo que aún no entregan imagen
        self._pending_clock = QElapsedTimer()
        self._playing = False
        self._video_plans = []
        self._audio_plans = []
        self._audio_gain_entries = []
        self._last_sent_gains = {}
        self._last_effects = {}
        self._media_sizes = {}

        self._timer = QTimer(self)
        self._timer.setInterval(33 if IS_MOBILE else TICK_MS)
        self._timer.timeout.connect(self._tick)

        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

        self._bind_timeline(ignore_missing=True)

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
        # Antes de sonar: las fuentes recién cargadas tienen el volumen sin fundido.
        self._apply_audio_transition_gains(max(0.0, timeline_time))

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
        if self._bound_timeline is not None:
            if (
                getattr(self._bound_timeline, "_on_audio_volume_changed", None)
                == self._on_audio_volume_changed
            ):
                self._bound_timeline._on_audio_volume_changed = None
            self._bound_timeline = None
        self._timer.stop()
        self.engine.close()

    def _bind_timeline(self, ignore_missing=False):
        try:
            timeline = self.get_timeline()
        except AttributeError:
            if ignore_missing:
                return
            raise
        if timeline is None or timeline is self._bound_timeline:
            return
        if self._bound_timeline is not None:
            if (
                getattr(self._bound_timeline, "_on_audio_volume_changed", None)
                == self._on_audio_volume_changed
            ):
                self._bound_timeline._on_audio_volume_changed = None
        timeline._on_audio_volume_changed = self._on_audio_volume_changed
        self._bound_timeline = timeline

    def _on_audio_volume_changed(self, audio_clip, audio_clip_id, volume, is_video_clip=False):
        index = None
        if audio_clip is not None:
            index = self._audio_object_indices.get(id(audio_clip))
        if index is None and audio_clip_id is not None:
            index_map = (
                self._video_clip_indices
                if is_video_clip
                else self._audio_clip_indices
            )
            index = index_map.get(audio_clip_id)
        if index is None:
            return

        vol = max(0.0, min(2.0, float(volume)))
        muted = bool(getattr(audio_clip, "muted", False)) if audio_clip is not None else False
        if audio_clip is not None and getattr(audio_clip, "volume", None) != vol:
            audio_clip.volume = vol

        can_update_cache = (
            self._last_meta is not None
            and self._last_clips is not None
            and 0 <= index < len(self._last_clips)
        )
        prev_cache = None
        if can_update_cache:
            entry = self._last_clips[index]
            prev_cache = (entry["volume"], entry["muted"], self._signature)
            entry["volume"] = vol
            entry["muted"] = muted
            self._signature = (*self._last_meta, repr(self._last_clips))

        try:
            self.engine.set_source_gain(index, vol, muted=muted)
            # La fuente quedó sin el factor de transición: volver a aplicarlo.
            self._last_sent_gains.pop(index, None)
            self._apply_audio_transition_gains(self.engine.position)
        except RuntimeError:
            if can_update_cache and prev_cache is not None:
                entry["volume"], entry["muted"], self._signature = prev_cache
            return

    # ---------------------------------------------------------------- timeline

    def _source_has_audio(self, path):
        if path not in self._has_audio:
            try:
                self._has_audio[path] = bool(self.engine.probe(path)["has_audio"])
            except RuntimeError:
                self._has_audio[path] = False
        return self._has_audio[path]

    def _media_size(self, clip):
        path = clip.source
        if path not in self._media_sizes:
            try:
                info = self.engine.probe(path)
                self._media_sizes[path] = (info.get("width", 0), info.get("height", 0))
            except RuntimeError:
                self._media_sizes[path] = (0, 0)
        return self._media_sizes[path]

    def _sync_timeline(self):
        """Envía el timeline al motor solo cuando cambió (con handles de transición)."""
        self._bind_timeline()
        project = self.get_project()
        timeline = self.get_timeline()
        clips = []
        indices = {}
        audio_indices = {}
        video_indices = {}
        audio_object_indices = {}
        audio_gain_entries = []

        plans = build_plans(project, timeline.clip_max_source_out, self._media_size)
        v_plans, a_plans = plans["video"], plans["audio"]
        v_left, v_right = plans["v_left"], plans["v_right"]
        va_left, va_right = plans["va_left"], plans["va_right"]
        a_left, a_right = plans["a_left"], plans["a_right"]

        # Clips de vídeo: decodificación extendida con handles si hay Cross Dissolve
        for clip in project.clips:
            if is_image_file(clip.source) or clip.duration <= 0:
                continue

            has_audio = (
                not getattr(clip, "audio_detached", False)
                and self._source_has_audio(clip.source)
            )
            volume = getattr(clip, "volume", 1.0)
            base_vol = 1.0 if volume is None else float(volume)
            muted = bool(getattr(clip, "muted", False))

            vlp, vrp = v_left.get(clip.id), v_right.get(clip.id)
            alp, arp = va_left.get(clip.id), va_right.get(clip.id)
            v_ext = extended_clip_window(clip, vlp, vrp, is_image=False)
            a_ext = extended_clip_window(clip, alp, arp, is_image=False)

            separate_audio = has_audio and (alp is not None or arp is not None or vlp is not None or vrp is not None)

            v_index = len(clips)
            indices[self.preview._clip_key(clip)] = v_index
            clips.append({
                "path": clip.source,
                "start": v_ext[0],
                "source_in": v_ext[1],
                "source_out": v_ext[2],
                "video": True,
                "audio": has_audio and not separate_audio,
                "volume": base_vol,
                "muted": muted,
            })

            if separate_audio:
                a_index = len(clips)
                clips.append({
                    "path": clip.source,
                    "start": a_ext[0],
                    "source_in": a_ext[1],
                    "source_out": a_ext[2],
                    "video": False,
                    "audio": True,
                    "volume": base_vol,
                    "muted": muted,
                })
                audio_object_indices[id(clip)] = a_index
                video_indices[clip.id] = a_index
                if alp is not None or arp is not None:
                    audio_gain_entries.append((a_index, clip, alp, arp))
            else:
                audio_object_indices[id(clip)] = v_index
                video_indices[clip.id] = v_index

        for audio in project.audio_clips:
            if audio.duration <= 0:
                continue

            alp, arp = a_left.get(audio.id), a_right.get(audio.id)
            a_ext = extended_clip_window(audio, alp, arp, is_image=False)
            index = len(clips)
            audio_object_indices[id(audio)] = index
            audio_id = getattr(audio, "id", getattr(audio, "audio_clip_id", None))
            if audio_id is not None:
                audio_indices[audio_id] = index
            volume = getattr(audio, "volume", 1.0)
            clips.append({
                "path": audio.source,
                "start": a_ext[0],
                "source_in": a_ext[1],
                "source_out": a_ext[2],
                "audio": True,
                "volume": 1.0 if volume is None else float(volume),
                "muted": bool(getattr(audio, "muted", False)),
            })
            if alp is not None or arp is not None:
                audio_gain_entries.append((index, audio, alp, arp))

        width, height = (int(v) for v in project.resolution)
        total = timeline.total_duration()
        signature = (width, height, total, repr(clips), repr(v_plans), repr(a_plans))

        if signature == self._signature:
            return

        if self._signature is None or self._signature[:2] != (width, height):
            self.engine.set_video_output(*preview_size(width, height))

        self.engine.set_clips(clips)
        self.engine.set_min_duration(total)
        self._clip_indices = indices
        self._audio_clip_indices = audio_indices
        self._video_clip_indices = video_indices
        self._audio_object_indices = audio_object_indices
        self._video_plans = v_plans
        self._audio_plans = a_plans
        self._audio_gain_entries = audio_gain_entries
        self._last_sent_gains = {}
        self._last_clips = clips
        self._last_meta = (width, height, total)
        self._signature = signature

    def _apply_audio_transition_gains(self, timeline_time):
        for index, item, alp, arp in getattr(self, "_audio_gain_entries", []):
            raw_vol = getattr(item, "volume", 1.0)
            base_vol = 1.0 if raw_vol is None else float(raw_vol)
            muted = bool(getattr(item, "muted", False))
            factor = 1.0
            if alp is not None:
                factor *= eval_audio_factor(alp, "to", timeline_time)
            if arp is not None:
                factor *= eval_audio_factor(arp, "from", timeline_time)
            eff_vol = max(0.0, base_vol * factor)
            prev = self._last_sent_gains.get(index)
            if prev is None or abs(prev[0] - eff_vol) > 1e-3 or prev[1] != muted:
                try:
                    self.engine.set_source_gain(index, eff_vol, muted)
                    self._last_sent_gains[index] = (eff_vol, muted)
                except Exception:
                    pass

    # ------------------------------------------------------------ presentación

    def _active_clips(self, timeline_time):
        clips_by_id = {c.id: c for c in self.get_project().clips}
        active_ids = set()
        active = []
        for c in self.get_project().clips:
            if c.timeline_start <= timeline_time < c.timeline_start + c.duration:
                active.append(c)
                active_ids.add(c.id)

        # Incluir ambos clips durante la ventana real de solapamiento de vídeo
        for plan in getattr(self, "_video_plans", []):
            if plan["has_overlap"] and plan["ov_start"] <= timeline_time < plan["ov_end"]:
                for cid in (plan["from_clip_id"], plan["to_clip_id"]):
                    if cid not in active_ids and cid in clips_by_id:
                        active.append(clips_by_id[cid])
                        active_ids.add(cid)

        return sorted(
            active,
            key=lambda c: (getattr(c, "track", 0) or 0, c.timeline_start),
        )

    def _layer_effects_at(self, timeline_time, active):
        clips_by_id = {c.id: c for c in active}
        effects = {}
        for plan in getattr(self, "_video_plans", []):
            if not plan["t_start"] <= timeline_time <= plan["t_end"]:
                continue
            for role in ("from", "to"):
                clip = clips_by_id.get(plan[f"{role}_clip_id"])
                if clip is None:
                    continue
                key = self.preview._clip_key(clip)
                effect = eval_video_effect(plan, role, timeline_time)
                effects[key] = combine_effects(effects[key], effect) if key in effects else effect
        return effects

    def _show(self, timeline_time, refresh=False):
        self._apply_audio_transition_gains(timeline_time)
        active = self._active_clips(timeline_time)
        keys = [self.preview._clip_key(c) for c in active]
        effects = self._layer_effects_at(timeline_time, active)
        # El paso del tiempo solo cambia la imagen si hay efectos animados; los
        # fotogramas nuevos y las transiciones se detectan aparte.
        time_changed = (
            timeline_time != getattr(self, "_last_preview_time", None)
            and any(has_animations(c.effects) for c in active)
        )
        self._last_preview_time = timeline_time

        changed = (
            refresh
            or keys != self._layer_ids
            or effects != self._last_effects
            or time_changed
        )
        video_keys = [k for k in keys if k in self._clip_indices]

        if refresh:
            self._pending = set(video_keys)
        elif changed:
            self._pending |= set(video_keys) - set(self._layer_ids)
        self._pending &= set(video_keys)
        self._layer_ids = keys
        self._last_effects = effects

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
            self.preview.show_layers(
                active,
                video_frames=frames,
                layer_effects=effects,
                timeline_time=timeline_time,
            )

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

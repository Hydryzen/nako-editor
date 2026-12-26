// Nako Engine - audio: FFmpeg (demux/decode/resample) + miniaudio + mixer propio.
// Formato interno: float32, 48 kHz, estéreo. Reloj maestro: frames entregados.
//
// Concurrencia:
//   ctl_mtx  serializa la API pública.
//   mix_mtx  protege la lista de fuentes y los saltos de posición (callback: try_lock).
//   Source::m protege el ring de cada fuente (callback: try_lock).
//   Orden de adquisición: ctl_mtx -> mix_mtx -> Source::m.

#define MINIAUDIO_IMPLEMENTATION
#include "miniaudio.h"

extern "C" {
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libavutil/opt.h>
#include <libavutil/channel_layout.h>
#include <libavutil/samplefmt.h>
#include <libswresample/swresample.h>
}

#include "internal.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {

using namespace nako;

constexpr int     CHANNELS = 2;
constexpr int64_t RING_CAP = 1 << 17;   // frames por fuente (~2.7 s), potencia de 2

struct Source {
    // Inmutable tras start().
    std::string path;
    int32_t     index = 0;
    int64_t     tl_start = 0;
    int64_t     media_in = 0;
    int64_t     media_out = 0;          // 0 => hasta el fin del medio
    ErrorQueue* errors = nullptr;

    std::atomic<int64_t> tl_end{0};     // válido si end_known
    std::atomic<bool>    end_known{false};
    std::atomic<bool>    failed{false};
    std::atomic<float>   gain{1.0f};
    std::atomic<int32_t> muted{0};

    // Ring indexado por frame de timeline: contiene [begin, end). Protegido por m.
    std::mutex m;
    std::vector<float> ring = std::vector<float>((size_t)RING_CAP * CHANNELS, 0.0f);
    int64_t  begin = 0;
    int64_t  end = 0;
    uint32_t generation = 1;            // cambia con cada seek
    int64_t  seek_to = 0;               // frame de timeline pedido

    std::atomic<bool> stop{false};
    std::thread worker;

    // Solo worker.
    AVFormatContext* fmt = nullptr;
    AVCodecContext*  dec = nullptr;
    SwrContext*      swr = nullptr;
    AVPacket*        pkt = nullptr;
    AVFrame*         frm = nullptr;
    int              stream = -1;
    int64_t          media_dur = 0;     // frames; 0 si se desconoce
    int64_t          cursor = -1;       // siguiente frame de medio; -1 => sin anclar
    int64_t          fallback = 0;      // ancla si no hay timestamps
    uint32_t         gen = 0;
    bool             decode_done = false;

    ~Source() {
        stop.store(true);
        if (worker.joinable()) worker.join();
        swr_free(&swr);
        av_frame_free(&frm);
        av_packet_free(&pkt);
        avcodec_free_context(&dec);
        avformat_close_input(&fmt);
    }

    void seek(int64_t tl_frame) {
        std::lock_guard<std::mutex> lk(m);
        begin = end = 0;
        seek_to = tl_frame;
        ++generation;
    }

    static int interrupt(void* self) { return static_cast<Source*>(self)->stop.load() ? 1 : 0; }

    bool open(std::string& err) {
        fmt = avformat_alloc_context();
        if (!fmt) { err = "sin memoria"; return false; }
        fmt->interrupt_callback = {&Source::interrupt, this};
        if (avformat_open_input(&fmt, path.c_str(), nullptr, nullptr) < 0) { err = "no se pudo abrir el archivo"; return false; }
        if (avformat_find_stream_info(fmt, nullptr) < 0) { err = "no se pudo leer la información de streams"; return false; }

        const AVCodec* codec = nullptr;
        stream = av_find_best_stream(fmt, AVMEDIA_TYPE_AUDIO, -1, -1, &codec, 0);
        if (stream < 0 || !codec) { err = "sin stream de audio decodificable"; return false; }
        AVStream* st = fmt->streams[stream];

        dec = avcodec_alloc_context3(codec);
        if (!dec || avcodec_parameters_to_context(dec, st->codecpar) < 0 ||
            avcodec_open2(dec, codec, nullptr) < 0) { err = "no se pudo abrir el decoder"; return false; }
        dec->pkt_timebase = st->time_base;

        if (st->duration > 0 && st->duration != AV_NOPTS_VALUE)
            media_dur = (int64_t)((double)st->duration * av_q2d(st->time_base) * SR + 0.5);
        else if (fmt->duration > 0 && fmt->duration != AV_NOPTS_VALUE)
            media_dur = (int64_t)((double)fmt->duration / AV_TIME_BASE * SR + 0.5);

        AVChannelLayout in{}, out{};
        av_channel_layout_default(&out, CHANNELS);
        if (dec->ch_layout.order != AV_CHANNEL_ORDER_UNSPEC && dec->ch_layout.nb_channels > 0)
            av_channel_layout_copy(&in, &dec->ch_layout);
        else
            av_channel_layout_default(&in, dec->ch_layout.nb_channels > 0 ? dec->ch_layout.nb_channels : 2);
        int r = swr_alloc_set_opts2(&swr, &out, AV_SAMPLE_FMT_FLT, SR,
                                    &in, dec->sample_fmt, dec->sample_rate, 0, nullptr);
        av_channel_layout_uninit(&in);
        av_channel_layout_uninit(&out);
        if (r < 0 || swr_init(swr) < 0) { err = "no se pudo crear el resampler"; return false; }

        pkt = av_packet_alloc();
        frm = av_frame_alloc();
        if (!pkt || !frm) { err = "sin memoria"; return false; }
        return true;
    }

    void set_end(int64_t media_end) {
        tl_end.store(tl_start + std::max<int64_t>(0, media_end - media_in));
        end_known.store(true);
    }

    bool stale() {
        std::lock_guard<std::mutex> lk(m);
        return generation != gen;
    }

    // Escribe en el ring a partir del frame de timeline t. Espera si está lleno.
    // Abandona si hay un seek nuevo o hay que parar.
    bool push(const float* src, int64_t n, int64_t t) {
        while (n > 0) {
            if (stop.load()) return false;
            {
                std::lock_guard<std::mutex> lk(m);
                if (generation != gen) return false;
                if (begin == end) begin = end = t;
                if (t < end) {
                    const int64_t skip = std::min(n, end - t);
                    src += skip * CHANNELS; n -= skip; t += skip;
                    continue;
                }
                int64_t space = RING_CAP - (end - begin);
                while (space > 0 && end < t) {          // hueco dentro del medio
                    const int64_t i = (end & (RING_CAP - 1)) * CHANNELS;
                    ring[i] = ring[i + 1] = 0.0f;
                    ++end; --space;
                }
                if (end == t) {
                    const int64_t chunk = std::min(n, space);
                    const int64_t first = std::min(chunk, RING_CAP - (t & (RING_CAP - 1)));
                    std::memcpy(&ring[(t & (RING_CAP - 1)) * CHANNELS], src,
                                (size_t)first * CHANNELS * sizeof(float));
                    std::memcpy(ring.data(), src + first * CHANNELS,
                                (size_t)(chunk - first) * CHANNELS * sizeof(float));
                    end += chunk; src += chunk * CHANNELS; n -= chunk; t += chunk;
                }
            }
            if (n > 0) nap(5);
        }
        return true;
    }

    // Recorta [pos, pos+n) del medio a [media_in, media_out) y lo publica.
    void emit(const float* s, int64_t n, int64_t pos) {
        const int64_t from = std::max(pos, media_in);
        int64_t to = pos + n;
        if (media_out > 0) {
            to = std::min(to, media_out);
            if (pos + n >= media_out) decode_done = true;
        }
        if (to <= from) return;
        push(s + (from - pos) * CHANNELS, to - from, tl_start + (from - media_in));
    }

    // Convierte frm (o drena el resampler si drain) y lo publica.
    void convert(bool drain) {
        const int in_n = drain ? 0 : frm->nb_samples;
        const int cap = swr_get_out_samples(swr, in_n);
        if (cap <= 0) return;
        std::vector<float> out((size_t)cap * CHANNELS);
        uint8_t* planes[1] = { reinterpret_cast<uint8_t*>(out.data()) };
        const int got = swr_convert(swr, planes, cap,
                                    drain ? nullptr : (const uint8_t**)frm->extended_data, in_n);
        if (got <= 0) return;

        int64_t pts_pos = -1;
        if (!drain && frm->best_effort_timestamp != AV_NOPTS_VALUE) {
            double secs = (double)frm->best_effort_timestamp * av_q2d(fmt->streams[stream]->time_base);
            if (fmt->start_time != AV_NOPTS_VALUE) secs -= (double)fmt->start_time / AV_TIME_BASE;
            pts_pos = std::max<int64_t>(0, (int64_t)(secs * SR + 0.5));
        }
        // El contador de muestras manda; se reancla solo ante saltos reales (>20 ms).
        if (cursor < 0) cursor = pts_pos >= 0 ? pts_pos : fallback;
        else if (pts_pos >= 0 && std::llabs(pts_pos - cursor) > SR / 50) cursor = pts_pos;

        const int64_t pos = cursor;
        cursor += got;
        emit(out.data(), got, pos);
    }

    void receive() {
        while (!stop.load() && !decode_done) {
            const int r = avcodec_receive_frame(dec, frm);
            if (r == AVERROR(EAGAIN) || r == AVERROR_EOF) return;
            if (r < 0) {
                errors->push(index, NAKO_ERR_DECODE_FAILED, "fallo al decodificar");
                return;
            }
            convert(false);
            av_frame_unref(frm);
            if (stale()) return;
        }
    }

    void do_seek(int64_t tl_frame) {
        const int64_t target = media_in + std::max<int64_t>(0, tl_frame - tl_start);
        const bool first = cursor < 0 && !decode_done;
        decode_done = false;
        cursor = -1;
        fallback = target;
        if (end_known.load() && tl_frame >= tl_end.load()) { decode_done = true; return; }
        if (first && target == 0) return;

        const AVRational tb = fmt->streams[stream]->time_base;
        int64_t ts = (int64_t)((double)target / SR / av_q2d(tb));
        if (fmt->start_time != AV_NOPTS_VALUE) ts += av_rescale_q(fmt->start_time, AV_TIME_BASE_Q, tb);
        if (av_seek_frame(fmt, stream, ts, AVSEEK_FLAG_BACKWARD) < 0 &&
            av_seek_frame(fmt, stream, 0, AVSEEK_FLAG_BACKWARD) < 0) {
            errors->push(index, NAKO_ERR_DECODE_FAILED, "seek fallido");
            decode_done = true;
            return;
        }
        avcodec_flush_buffers(dec);
        swr_close(swr);
        swr_init(swr);
    }

    void run() {
        std::string err;
        if (!open(err)) {
            if (!stop.load()) errors->push(index, NAKO_ERR_OPEN_FAILED, err);
            failed.store(true);
            return;
        }
        if (media_out > 0) set_end(media_out);
        else if (media_dur > 0) set_end(media_dur);

        while (!stop.load()) {
            int64_t target = 0;
            bool moved = false;
            {
                std::lock_guard<std::mutex> lk(m);
                if (generation != gen) { gen = generation; target = seek_to; moved = true; }
            }
            if (moved) { do_seek(target); continue; }
            if (decode_done) { nap(5); continue; }

            const int r = av_read_frame(fmt, pkt);
            if (r == AVERROR(EAGAIN)) { nap(2); continue; }
            if (r < 0) {
                if (r != AVERROR_EOF && !stop.load())
                    errors->push(index, NAKO_ERR_DECODE_FAILED, "fallo de lectura");
                avcodec_send_packet(dec, nullptr);
                receive();
                if (stale()) continue;
                convert(true);
                if (stale()) continue;
                if (!end_known.load() && cursor >= 0) set_end(cursor);
                end_known.store(true);
                decode_done = true;
                continue;
            }
            if (pkt->stream_index == stream && avcodec_send_packet(dec, pkt) >= 0) receive();
            av_packet_unref(pkt);
        }
    }

    // Callback: mezcla [pos, pos+n) y consume. Sin esperas ni reservas.
    void mix(float* dst, int64_t pos, int64_t n, float master) {
        std::unique_lock<std::mutex> lk(m, std::try_to_lock);
        if (!lk.owns_lock()) return;
        const int64_t from = std::max(pos, begin);
        int64_t to = std::min(pos + n, end);
        if (end_known.load()) to = std::min(to, tl_end.load());
        const float g = muted.load() ? 0.0f : gain.load() * master;
        for (int64_t f = from; f < to; ++f) {
            const int64_t i = (f & (RING_CAP - 1)) * CHANNELS;
            const int64_t o = (f - pos) * CHANNELS;
            dst[o]     += ring[i] * g;
            dst[o + 1] += ring[i + 1] * g;
        }
        if (pos + n > begin) begin = std::min(pos + n, end);
    }
};

std::unique_ptr<Source> make_audio_source(const NakoClip& d, int32_t index, int64_t pos,
                                          ErrorQueue* errors) {
    auto s = std::make_unique<Source>();
    s->errors    = errors;
    s->index     = index;
    s->path      = d.path;
    s->tl_start  = us_to_frames(std::max<int64_t>(0, d.timeline_start_us));
    s->media_in  = us_to_frames(std::max<int64_t>(0, d.source_in_us));
    s->media_out = d.source_out_us > 0 ? us_to_frames(d.source_out_us) : 0;
    s->gain.store(std::max(0.0f, d.volume));
    s->muted.store(d.muted);
    s->seek_to   = pos;
    s->worker = std::thread([src = s.get()] {
        try { src->run(); }
        catch (...) {
            src->errors->push(src->index, NAKO_ERR_DECODE_FAILED, "excepción en el decodificador");
            src->failed.store(true);
        }
    });
    return s;
}

using Sources = std::vector<std::unique_ptr<Source>>;
using Videos  = std::vector<std::unique_ptr<VideoSource>>;

} // namespace

struct NakoPlayer {
    ma_device device{};
    bool device_inited = false;

    std::mutex ctl_mtx;
    std::mutex mix_mtx;
    Sources sources;
    Videos  videos;                     // ordenados por pista
    int     video_w = 1280, video_h = 720;
    uint8_t background[3] = {0, 0, 0};

    std::atomic<int32_t> state{NAKO_STATE_STOPPED};
    std::atomic<int64_t> position{0};
    std::atomic<int64_t> min_duration{0};
    std::atomic<float>   gain{1.0f};
    std::atomic<int32_t> muted{0};
    ErrorQueue errors;

    // Requiere mix_mtx o ctl_mtx. complete=false si falta conocer algún final.
    int64_t duration(bool* complete = nullptr) const {
        int64_t d = min_duration.load();
        bool all = true;
        for (auto& s : sources) {
            if (s->failed.load()) continue;
            if (!s->end_known.load()) { all = false; continue; }
            d = std::max(d, s->tl_end.load());
        }
        for (auto& v : videos) {
            if (v->failed.load()) continue;
            if (!v->end_known.load()) { all = false; continue; }
            d = std::max(d, v->tl_end.load());
        }
        if (complete) *complete = all;
        return d;
    }

    // Requiere ctl_mtx.
    void move_to(int64_t frame) {
        std::lock_guard<std::mutex> lk(mix_mtx);
        for (auto& s : sources) s->seek(frame);
        position.store(frame);
        for (auto& v : videos) v->seek(frame);
    }
};

namespace {

void data_callback(ma_device* dev, void* out, const void*, ma_uint32 frames) {
    auto* p = static_cast<NakoPlayer*>(dev->pUserData);
    float* dst = static_cast<float*>(out);
    std::memset(dst, 0, (size_t)frames * CHANNELS * sizeof(float));

    std::unique_lock<std::mutex> lk(p->mix_mtx, std::try_to_lock);
    if (!lk.owns_lock() || p->state.load() != NAKO_STATE_PLAYING) return;

    const int64_t pos = p->position.load();
    const float master = p->muted.load() ? 0.0f : p->gain.load();
    for (auto& s : p->sources)
        if (!s->failed.load()) s->mix(dst, pos, frames, master);
    for (size_t i = 0; i < (size_t)frames * CHANNELS; ++i)
        dst[i] = std::clamp(dst[i], -1.0f, 1.0f);

    int64_t next = pos + frames;
    bool complete = false;
    const int64_t dur = p->duration(&complete);
    if (complete && dur > 0 && next >= dur) {
        next = dur;
        int32_t expected = NAKO_STATE_PLAYING;
        p->state.compare_exchange_strong(expected, NAKO_STATE_ENDED);
    }
    p->position.store(next);
}

} // namespace

extern "C" {

NakoPlayer* nako_player_create(void) {
    try {
        auto p = std::make_unique<NakoPlayer>();
        ma_device_config cfg = ma_device_config_init(ma_device_type_playback);
        cfg.playback.format   = ma_format_f32;
        cfg.playback.channels = CHANNELS;
        cfg.sampleRate        = SR;
        cfg.dataCallback      = data_callback;
        cfg.pUserData         = p.get();
        if (ma_device_init(nullptr, &cfg, &p->device) != MA_SUCCESS) return nullptr;
        p->device_inited = true;
        if (ma_device_start(&p->device) != MA_SUCCESS) {
            ma_device_uninit(&p->device);
            return nullptr;
        }
        return p.release();
    } catch (...) {
        return nullptr;
    }
}

void nako_player_destroy(NakoPlayer* p) {
    if (!p) return;
    if (p->device_inited) ma_device_uninit(&p->device);   // detiene el callback
    delete p;
}

int nako_player_set_clips(NakoPlayer* p, const NakoClip* clips, int32_t count) {
    if (!p || count < 0 || (count > 0 && !clips)) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    Sources audio;   // tras el swap contienen lo anterior y lo destruyen sin mix_mtx
    Videos video;
    try {
        const int64_t pos = p->position.load();
        for (int32_t i = 0; i < count; ++i) {
            const NakoClip& d = clips[i];
            if (!d.path) continue;
            if (d.flags & NAKO_CLIP_VIDEO)
                video.push_back(make_video_source(d, i, p->video_w, p->video_h, &p->position, &p->errors));
            if (d.flags & NAKO_CLIP_AUDIO)
                audio.push_back(make_audio_source(d, i, pos, &p->errors));
        }
        std::stable_sort(video.begin(), video.end(),
                         [](const auto& a, const auto& b) { return a->track < b->track; });
    } catch (...) {
        return NAKO_ERR_OPEN_FAILED;
    }
    {
        std::lock_guard<std::mutex> lk(p->mix_mtx);
        const int64_t pos = p->position.load();
        for (auto& s : audio) s->seek(pos);
        p->sources.swap(audio);
        p->videos.swap(video);
        int32_t expected = NAKO_STATE_ENDED;
        p->state.compare_exchange_strong(expected, NAKO_STATE_PAUSED);
    }
    return NAKO_OK;
}

int nako_player_set_timeline(NakoPlayer* p, const NakoSource* sources, int32_t count) {
    if (!p || count < 0 || (count > 0 && !sources)) return NAKO_ERR_INVALID_ARG;
    try {
        std::vector<NakoClip> clips((size_t)count);
        for (int32_t i = 0; i < count; ++i) {
            const NakoSource& s = sources[i];
            clips[i] = {s.path, s.timeline_start_us, s.source_in_us, s.source_out_us,
                        NAKO_CLIP_AUDIO, 0, s.volume, s.muted, 1.0f};
        }
        return nako_player_set_clips(p, clips.data(), count);
    } catch (...) {
        return NAKO_ERR_OPEN_FAILED;
    }
}

int nako_player_set_video_output(NakoPlayer* p, int32_t width, int32_t height,
                                 uint8_t r, uint8_t g, uint8_t b) {
    if (!p || width < 1 || height < 1 || width > 8192 || height > 8192) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    p->video_w = width;
    p->video_h = height;
    p->background[0] = r;
    p->background[1] = g;
    p->background[2] = b;
    for (auto& v : p->videos) v->resize(width, height);
    return NAKO_OK;
}

int nako_player_get_video_frame(NakoPlayer* p, uint8_t* buffer, int64_t capacity,
                                NakoVideoInfo* info) {
    if (!p || !info) return NAKO_ERR_INVALID_ARG;
    std::vector<std::pair<std::shared_ptr<const Picture>, float>> layers;
    int w, h;
    uint8_t bg[4];
    int64_t pos;
    bool ready = true;
    try {
        std::lock_guard<std::mutex> ctl(p->ctl_mtx);
        w = p->video_w;
        h = p->video_h;
        std::memcpy(bg, p->background, 3);
        bg[3] = 255;
        pos = p->position.load();
        // Al terminar se mantiene el último fotograma.
        const int64_t at = p->state.load() == NAKO_STATE_ENDED && pos > 0 ? pos - 1 : pos;
        for (auto& v : p->videos) {
            if (v->failed.load() || at < v->tl_start) continue;
            if (v->end_known.load() && at >= v->tl_end.load()) continue;
            auto pic = v->picture(at);
            if (!pic || pic->width > w || pic->height > h) { ready = false; continue; }
            layers.emplace_back(std::move(pic), v->opacity);
        }
    } catch (...) {
        return NAKO_ERR_DECODE_FAILED;
    }

    const uint64_t previous = info->serial;
    uint64_t serial = 1469598103934665603ULL;   // FNV-1a
    auto mix = [&serial](uint64_t v) { serial = (serial ^ v) * 1099511628211ULL; };
    mix((uint64_t)w); mix((uint64_t)h); mix(bg[0]); mix(bg[1]); mix(bg[2]);
    for (auto& l : layers) { mix(l.first->serial); mix((uint64_t)(l.second * 1000)); }

    info->width = w;
    info->height = h;
    info->stride = w * 4;
    info->ready = ready ? 1 : 0;
    info->position_us = frames_to_us(pos);
    if (!buffer || capacity < (int64_t)w * h * 4) return NAKO_ERR_INVALID_ARG;
    info->serial = serial;
    if (serial == previous) return NAKO_VIDEO_UNCHANGED;

    for (int x = 0; x < w; ++x) std::memcpy(buffer + (size_t)x * 4, bg, 4);
    for (int y = 1; y < h; ++y) std::memcpy(buffer + (size_t)y * w * 4, buffer, (size_t)w * 4);
    for (auto& [pic, opacity] : layers) {
        const int ox = (w - pic->width) / 2, oy = (h - pic->height) / 2;
        for (int y = 0; y < pic->height; ++y) {
            uint8_t* dst = buffer + ((size_t)(oy + y) * w + ox) * 4;
            const uint8_t* src = pic->pixels.get() + (size_t)y * pic->width * 4;
            if (pic->opaque && opacity >= 1.0f) {
                std::memcpy(dst, src, (size_t)pic->width * 4);
                continue;
            }
            const int op = (int)(opacity * 256);
            for (int x = 0; x < pic->width; ++x, dst += 4, src += 4) {
                const int a = (pic->opaque ? 255 : src[3]) * op >> 8;
                for (int c = 0; c < 3; ++c)
                    dst[c] = (uint8_t)((src[c] * a + dst[c] * (255 - a) + 127) / 255);
            }
        }
    }
    return NAKO_OK;
}

int nako_player_get_clip_frame(NakoPlayer* p, int32_t clip_index, uint8_t* buffer,
                               int64_t capacity, NakoVideoInfo* info) {
    if (!p || !info) return NAKO_ERR_INVALID_ARG;
    std::shared_ptr<const Picture> pic;
    int64_t pos = 0;
    {
        std::lock_guard<std::mutex> ctl(p->ctl_mtx);
        pos = p->position.load();
        const int64_t at = p->state.load() == NAKO_STATE_ENDED && pos > 0 ? pos - 1 : pos;
        for (auto& v : p->videos) {
            if (v->index != clip_index || v->failed.load() || at < v->tl_start) continue;
            if (v->end_known.load() && at >= v->tl_end.load()) continue;
            pic = v->picture(at);
        }
    }
    if (!pic) return NAKO_ERR_NOT_FOUND;
    const uint64_t previous = info->serial;
    info->width = pic->width;
    info->height = pic->height;
    info->stride = pic->width * 4;
    info->ready = 1;
    info->position_us = frames_to_us(pos);
    const int64_t size = (int64_t)pic->width * pic->height * 4;
    if (!buffer || capacity < size) return NAKO_ERR_INVALID_ARG;
    info->serial = pic->serial;
    if (pic->serial == previous) return NAKO_VIDEO_UNCHANGED;
    std::memcpy(buffer, pic->pixels.get(), (size_t)size);
    return NAKO_OK;
}

// Reproduce desde la posición actual; tras el final, desde cero.
int nako_player_play(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    if (p->state.load() == NAKO_STATE_ENDED) p->move_to(0);
    p->state.store(NAKO_STATE_PLAYING);
    return NAKO_OK;
}

int nako_player_pause(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    int32_t expected = NAKO_STATE_PLAYING;
    p->state.compare_exchange_strong(expected, NAKO_STATE_PAUSED);
    return NAKO_OK;
}

int nako_player_resume(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    int32_t expected = NAKO_STATE_PAUSED;
    p->state.compare_exchange_strong(expected, NAKO_STATE_PLAYING);
    return NAKO_OK;
}

int nako_player_stop(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    p->state.store(NAKO_STATE_STOPPED);
    p->move_to(0);
    return NAKO_OK;
}

int nako_player_seek(NakoPlayer* p, int64_t position_us) {
    if (!p || position_us < 0) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    int32_t expected = NAKO_STATE_ENDED;
    p->state.compare_exchange_strong(expected, NAKO_STATE_PAUSED);
    p->move_to(us_to_frames(position_us));
    return NAKO_OK;
}

int nako_player_set_volume(NakoPlayer* p, float volume) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    p->gain.store(std::max(0.0f, volume));
    return NAKO_OK;
}

int nako_player_set_muted(NakoPlayer* p, int32_t muted) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    p->muted.store(muted ? 1 : 0);
    return NAKO_OK;
}

int nako_player_set_source_gain(NakoPlayer* p, int32_t source_index, float volume, int32_t muted) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    for (auto& s : p->sources) {
        if (s->index != source_index) continue;
        s->gain.store(std::max(0.0f, volume));
        s->muted.store(muted ? 1 : 0);
        return NAKO_OK;
    }
    return NAKO_ERR_NOT_FOUND;
}

int nako_player_set_min_duration_us(NakoPlayer* p, int64_t duration_us) {
    if (!p || duration_us < 0) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    p->min_duration.store(us_to_frames(duration_us));
    return NAKO_OK;
}

int64_t nako_player_get_position_us(NakoPlayer* p) {
    if (!p) return -1;
    return frames_to_us(p->position.load());
}

int32_t nako_player_get_state(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    return p->state.load();
}

int64_t nako_player_get_duration_us(NakoPlayer* p) {
    if (!p) return -1;
    std::lock_guard<std::mutex> ctl(p->ctl_mtx);
    return frames_to_us(p->duration());
}

int nako_player_pop_error(NakoPlayer* p, int32_t* source_index, int32_t* error_code,
                          char* message, int32_t message_capacity) {
    if (!p || !source_index || !error_code) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> lk(p->errors.m);
    if (p->errors.items.empty()) return NAKO_ERR_NOT_FOUND;
    const ErrorItem& e = p->errors.items.front();
    *source_index = e.source_index;
    *error_code   = e.code;
    if (message && message_capacity > 0) {
        const int32_t n = std::min((int32_t)e.message.size(), message_capacity - 1);
        std::memcpy(message, e.message.data(), (size_t)n);
        message[n] = '\0';
    }
    p->errors.items.pop_front();
    return NAKO_OK;
}

void nako_player_clear_errors(NakoPlayer* p) {
    if (!p) return;
    std::lock_guard<std::mutex> lk(p->errors.m);
    p->errors.items.clear();
}

} // extern "C"

// Nako Editor - Motor de audio E1 (revision integral)
// FFmpeg (demux/decode/resample) + miniaudio 0.11.26 (WASAPI) + mixer propio.
// Formato interno: float32, 48 kHz, estéreo intercalado.
// Reloj maestro: frames entregados al dispositivo. Tiempos públicos en microsegundos.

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

#include "audio.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr int     SR         = 48000;
constexpr int     CHANNELS   = 2;
constexpr int64_t US_PER_S   = 1000000;
constexpr int     RING_SECS  = 4;      // capacidad del ring por fuente
constexpr int     CB_MAX_FRM = 16384;  // techo duro del callback (por si acaso)

inline int64_t us_to_frames(int64_t us) { return (us * SR) / US_PER_S; }
inline int64_t frames_to_us(int64_t f)  { return (f * US_PER_S) / SR; }

struct ErrorItem {
    int32_t source_index;
    int32_t code;
    std::string message;
};

void player_push_error(NakoPlayer* p, int32_t idx, int32_t code, const std::string& msg);
void player_recompute_duration(NakoPlayer* p);

// ---------------------------------------------------------------------------
// Una fuente.
//
// PROTOCOLO DE PROPIEDAD (ring):
//   - write_frame : escrito EXCLUSIVAMENTE por el worker.
//                   Indica el siguiente frame global que el worker va a escribir.
//   - read_frame  : escrito EXCLUSIVAMENTE por el callback.
//                   Indica el siguiente frame global que el callback va a leer.
//   - Los datos en ring[frame & mask] para frame en [read_frame, write_frame)
//     son visibles para el callback. Fuera de ese rango el worker puede escribir.
//   - El worker nunca escribe por debajo de write_frame ni por encima de
//     read_frame + cap (si esta lleno, espera y reintenta el mismo bloque).
//   - El callback solo lee [read_frame, write_frame) y avanza read_frame.
//   - Un seek se comunica con seek_epoch; el callback detecta el cambio de
//     epoch y resetea read_frame = write_frame = seek_target_global; luego
//     publica ring_epoch = seek_epoch. El worker, al ver ring_epoch == seek_epoch,
//     busca en el decoder y empieza a escribir en seek_target_global.
// ---------------------------------------------------------------------------
struct Source {
    NakoSource  desc{};
    std::string path;
    int32_t     index = 0;
    NakoPlayer* owner = nullptr;

    // Ventana en timeline (frames globales).
    int64_t tl_start_frame  = 0;
    int64_t tl_end_frame    = 0;   // 0 => hasta fin real
    int64_t media_in_frame  = 0;
    int64_t media_out_frame = 0;   // 0 => hasta fin real

    std::atomic<bool>     opened{false};
    std::atomic<bool>     failed{false};
    std::atomic<bool>     eof{false};
    std::atomic<int64_t>  media_duration_frame{-1};

    // Ring
    std::vector<float>    ring;
    int64_t               ring_cap_frames = 0;   // potencia de 2
    std::atomic<int64_t>  write_frame{0};        // worker
    std::atomic<int64_t>  read_frame{0};         // callback
    std::atomic<uint32_t> ring_epoch{0};         // callback publica aqui

    // Seek
    std::atomic<uint32_t> seek_epoch{0};
    std::atomic<int64_t>  seek_target_global{0};

    std::atomic<bool> worker_stop{false};
    std::thread worker;

    // Recursos FFmpeg (solo worker)
    AVFormatContext* fmt = nullptr;
    AVCodecContext*  dec = nullptr;
    SwrContext*      swr = nullptr;
    int              stream_index = -1;
    AVPacket*        pkt = nullptr;
    AVFrame*         frm = nullptr;
    int64_t          next_out_frame = 0;

    // Ganancia/mute
    std::atomic<float>   gain{1.0f};
    std::atomic<int32_t> muted{0};

    Source() = default;
    ~Source() { stop_worker(); close_ffmpeg(); }

    void close_ffmpeg() {
        if (swr) { swr_free(&swr); swr = nullptr; }
        if (frm) { av_frame_free(&frm); frm = nullptr; }
        if (pkt) { av_packet_free(&pkt); pkt = nullptr; }
        if (dec) { avcodec_free_context(&dec); dec = nullptr; }
        if (fmt) { avformat_close_input(&fmt); fmt = nullptr; }
        stream_index = -1;
    }

    void stop_worker() {
        worker_stop.store(true, std::memory_order_release);
        if (worker.joinable()) worker.join();
    }

    int open_media(std::string& err) {
        int r = avformat_open_input(&fmt, path.c_str(), nullptr, nullptr);
        if (r < 0) { err = "avformat_open_input fallo"; return NAKO_ERR_OPEN_FAILED; }
        r = avformat_find_stream_info(fmt, nullptr);
        if (r < 0) { err = "avformat_find_stream_info fallo"; return NAKO_ERR_OPEN_FAILED; }

        stream_index = av_find_best_stream(fmt, AVMEDIA_TYPE_AUDIO, -1, -1, nullptr, 0);
        if (stream_index < 0) { err = "sin stream de audio"; return NAKO_ERR_OPEN_FAILED; }

        AVStream* st = fmt->streams[stream_index];
        const AVCodec* codec = avcodec_find_decoder(st->codecpar->codec_id);
        if (!codec) { err = "decoder no encontrado"; return NAKO_ERR_OPEN_FAILED; }

        dec = avcodec_alloc_context3(codec);
        if (!dec) { err = "avcodec_alloc_context3 fallo"; return NAKO_ERR_OPEN_FAILED; }
        r = avcodec_parameters_to_context(dec, st->codecpar);
        if (r < 0) { err = "avcodec_parameters_to_context fallo"; return NAKO_ERR_OPEN_FAILED; }
        r = avcodec_open2(dec, codec, nullptr);
        if (r < 0) { err = "avcodec_open2 fallo"; return NAKO_ERR_OPEN_FAILED; }

        if (st->duration > 0 && st->time_base.den > 0) {
            double secs = (double)st->duration * av_q2d(st->time_base);
            media_duration_frame.store((int64_t)(secs * SR + 0.5));
        } else if (fmt->duration > 0 && fmt->duration != AV_NOPTS_VALUE) {
            double secs = (double)fmt->duration / (double)AV_TIME_BASE;
            media_duration_frame.store((int64_t)(secs * SR + 0.5));
        }

        AVChannelLayout out_layout;
        av_channel_layout_default(&out_layout, CHANNELS);
        swr = swr_alloc();
        if (!swr) { err = "swr_alloc fallo"; return NAKO_ERR_OPEN_FAILED; }

        AVChannelLayout in_layout;
        if (dec->ch_layout.order != AV_CHANNEL_ORDER_UNSPEC && dec->ch_layout.nb_channels > 0) {
            av_channel_layout_copy(&in_layout, &dec->ch_layout);
        } else {
            av_channel_layout_default(&in_layout, dec->ch_layout.nb_channels > 0 ? dec->ch_layout.nb_channels : 2);
        }
        av_opt_set_chlayout(swr, "in_chlayout",  &in_layout,  0);
        av_opt_set_chlayout(swr, "out_chlayout", &out_layout, 0);
        av_opt_set_int(swr, "in_sample_rate",  dec->sample_rate > 0 ? dec->sample_rate : SR, 0);
        av_opt_set_int(swr, "out_sample_rate", SR, 0);
        av_opt_set_sample_fmt(swr, "in_sample_fmt",  dec->sample_fmt, 0);
        av_opt_set_sample_fmt(swr, "out_sample_fmt", AV_SAMPLE_FMT_FLT, 0);
        r = swr_init(swr);
        av_channel_layout_uninit(&in_layout);
        av_channel_layout_uninit(&out_layout);
        if (r < 0) { err = "swr_init fallo"; return NAKO_ERR_OPEN_FAILED; }

        pkt = av_packet_alloc();
        frm = av_frame_alloc();
        if (!pkt || !frm) { err = "alloc pkt/frm fallo"; return NAKO_ERR_OPEN_FAILED; }
        return NAKO_OK;
    }

    int seek_media_frame(int64_t target_media_frame) {
        if (!fmt || !dec || stream_index < 0) return NAKO_ERR_INVALID_ARG;
        if (target_media_frame < 0) target_media_frame = 0;
        AVStream* st = fmt->streams[stream_index];
        double secs = (double)target_media_frame / SR;
        int64_t ts = (int64_t)(secs / av_q2d(st->time_base));
        int r = av_seek_frame(fmt, stream_index, ts, AVSEEK_FLAG_BACKWARD);
        if (r < 0) return NAKO_ERR_DECODE_FAILED;
        avcodec_flush_buffers(dec);
        if (swr) {
            swr_close(swr);
            swr_init(swr);
            // Drenar retardo residual del resampler.
            uint8_t* drain[1] = { nullptr };
            swr_convert(swr, drain, 0, nullptr, 0);
        }
        next_out_frame = target_media_frame;
        return NAKO_OK;
    }

    // Escribe nframes en el ring a partir de global_frame. No descarta muestras:
    // si el ring esta lleno, espera hasta que haya hueco (o el worker deba parar).
    // Rellena con silencio solo si global_frame > write_frame (hueco real).
    bool ring_push_wait(const float* samples, int64_t nframes, int64_t global_frame) {
        int64_t remaining = nframes;
        const float* src = samples;
        int64_t pos_frame = global_frame;

        while (remaining > 0) {
            if (worker_stop.load(std::memory_order_acquire)) return false;

            int64_t w = write_frame.load(std::memory_order_acquire);
            int64_t r = read_frame.load(std::memory_order_acquire);

            // Hueco: si pos_frame > w, rellenar silencio hasta pos_frame.
            if (pos_frame > w) {
                int64_t freef = ring_cap_frames - (w - r);
                if (freef <= 0) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(2));
                    continue;
                }
                int64_t gap = pos_frame - w;
                int64_t fill = std::min(gap, freef);
                while (fill > 0) {
                    int64_t idx = (w & (ring_cap_frames - 1)) * CHANNELS;
                    int64_t chunk = std::min(fill, ring_cap_frames - (w & (ring_cap_frames - 1)));
                    std::memset(&ring[idx], 0, (size_t)chunk * CHANNELS * sizeof(float));
                    w += chunk; fill -= chunk;
                }
                write_frame.store(w, std::memory_order_release);
                continue;
            }
            if (pos_frame < w) {
                int64_t skip = w - pos_frame;
                if (skip >= remaining) return true;
                src += skip * CHANNELS;
                remaining -= skip;
                pos_frame = w;
            }

            int64_t freef = ring_cap_frames - (w - r);
            if (freef <= 0) {
                std::this_thread::sleep_for(std::chrono::milliseconds(2));
                continue;
            }
            int64_t chunk = std::min(remaining, freef);
            // copia circular
            int64_t idx = (pos_frame & (ring_cap_frames - 1)) * CHANNELS;
            int64_t first = std::min(chunk, ring_cap_frames - (pos_frame & (ring_cap_frames - 1)));
            std::memcpy(&ring[idx], src, (size_t)first * CHANNELS * sizeof(float));
            if (first < chunk) {
                std::memcpy(&ring[0], src + first * CHANNELS,
                            (size_t)(chunk - first) * CHANNELS * sizeof(float));
            }
            write_frame.store(pos_frame + chunk, std::memory_order_release);
            src += chunk * CHANNELS;
            remaining -= chunk;
            pos_frame += chunk;
        }
        return true;
    }

    void worker_main() {
        std::string err;
        int rc = open_media(err);
        if (rc != NAKO_OK) {
            failed.store(true, std::memory_order_release);
            eof.store(true, std::memory_order_release);
            if (owner) player_push_error(owner, index, rc, err);
            return;
        }
        int64_t md = media_duration_frame.load(std::memory_order_acquire);
        int64_t eff_end = media_out_frame;
        if (eff_end <= 0 && md > 0) eff_end = md;
        media_out_frame = eff_end;
        int64_t dur_frames = eff_end > 0 ? (eff_end - media_in_frame) : 0;
        if (dur_frames < 0) dur_frames = 0;
        tl_end_frame = tl_start_frame + dur_frames;
        opened.store(true, std::memory_order_release);
        if (owner) player_recompute_duration(owner);

        uint32_t seen_epoch = seek_epoch.load(std::memory_order_acquire);

        while (!worker_stop.load(std::memory_order_acquire)) {
            uint32_t cur_epoch = seek_epoch.load(std::memory_order_acquire);
            if (cur_epoch != seen_epoch) {
                seen_epoch = cur_epoch;
                int64_t tgt_global = seek_target_global.load(std::memory_order_acquire);
                // El callback puede haber reseteado read/write; esperamos a que
                // publique ring_epoch == cur_epoch antes de escribir.
                while (!worker_stop.load(std::memory_order_acquire) &&
                       ring_epoch.load(std::memory_order_acquire) != cur_epoch) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                }
                if (worker_stop.load(std::memory_order_acquire)) return;

                int64_t tgt_media = media_in_frame + (tgt_global - tl_start_frame);
                if (tgt_media < media_in_frame) tgt_media = media_in_frame;
                int sr = seek_media_frame(tgt_media);
                if (sr != NAKO_OK) {
                    failed.store(true, std::memory_order_release);
                    if (owner) player_push_error(owner, index, sr, "seek fallo");
                    return;
                }
                eof.store(false, std::memory_order_release);
                // write_frame ya fue fijado a tgt_global por el callback.
                continue;
            }

            if (eof.load(std::memory_order_acquire)) {
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
                continue;
            }

            int64_t w = write_frame.load(std::memory_order_acquire);
            int64_t r = read_frame.load(std::memory_order_acquire);
            if (w - r >= ring_cap_frames) {
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
                continue;
            }

            int ret = av_read_frame(fmt, pkt);
            if (ret == AVERROR_EOF) {
                avcodec_send_packet(dec, nullptr);
                drain_decoder();
                flush_resampler();
                eof.store(true, std::memory_order_release);
                continue;
            }
            if (ret < 0) {
                avcodec_send_packet(dec, nullptr);
                drain_decoder();
                flush_resampler();
                eof.store(true, std::memory_order_release);
                continue;
            }
            if (pkt->stream_index != stream_index) {
                av_packet_unref(pkt);
                continue;
            }
            ret = avcodec_send_packet(dec, pkt);
            av_packet_unref(pkt);
            if (ret < 0 && ret != AVERROR(EAGAIN)) continue;
            drain_decoder();
        }
    }

    void flush_resampler() {
        if (!swr) return;
        // Drenar las muestras pendientes del resampler.
        for (;;) {
            int out_cap = 1024;
            std::vector<float> out((size_t)out_cap * CHANNELS);
            uint8_t* out_planes[1] = { reinterpret_cast<uint8_t*>(out.data()) };
            int out_nb = swr_convert(swr, out_planes, out_cap, nullptr, 0);
            if (out_nb <= 0) break;
            int64_t frame_media_pos = next_out_frame;
            next_out_frame += out_nb;
            push_decoded(out.data(), out_nb, frame_media_pos);
        }
    }

    void drain_decoder() {
        while (true) {
            int ret = avcodec_receive_frame(dec, frm);
            if (ret == AVERROR(EAGAIN) || ret == AVERROR_EOF) break;
            if (ret < 0) {
                failed.store(true, std::memory_order_release);
                if (owner) player_push_error(owner, index, NAKO_ERR_DECODE_FAILED, "receive_frame fallo");
                break;
            }
            int64_t frame_media_pos = next_out_frame;
            int64_t ts = (frm->best_effort_timestamp != AV_NOPTS_VALUE)
                       ? frm->best_effort_timestamp : frm->pts;
            if (ts != AV_NOPTS_VALUE && stream_index >= 0) {
                AVStream* st = fmt->streams[stream_index];
                double secs = (double)ts * av_q2d(st->time_base);
                if (secs >= 0.0) frame_media_pos = (int64_t)(secs * SR + 0.5);
            }
            int in_nb = frm->nb_samples;
            int out_cap = swr_get_out_samples(swr, in_nb);
            if (out_cap <= 0) { av_frame_unref(frm); continue; }
            std::vector<float> out((size_t)out_cap * CHANNELS);
            uint8_t* out_planes[1] = { reinterpret_cast<uint8_t*>(out.data()) };
            int out_nb = swr_convert(swr, out_planes, out_cap,
                                     (const uint8_t**)frm->extended_data, in_nb);
            av_frame_unref(frm);
            if (out_nb <= 0) continue;
            next_out_frame = frame_media_pos + out_nb;
            push_decoded(out.data(), out_nb, frame_media_pos);
        }
    }

    void push_decoded(const float* samples, int64_t nframes, int64_t frame_media_pos) {
        int64_t skip = 0;
        if (frame_media_pos < media_in_frame) {
            skip = media_in_frame - frame_media_pos;
            if (skip >= nframes) return;
        }
        int64_t keep = nframes - skip;
        int64_t media_pos = frame_media_pos + skip;
        if (media_out_frame > 0) {
            if (media_pos >= media_out_frame) return;
            int64_t allowed = media_out_frame - media_pos;
            if (keep > allowed) keep = allowed;
        }
        if (keep <= 0) return;
        int64_t tl_frame = tl_start_frame + (media_pos - media_in_frame);
        if (tl_end_frame > 0 && tl_frame + keep > tl_end_frame) {
            int64_t allowed = tl_end_frame - tl_frame;
            if (allowed <= 0) return;
            if (keep > allowed) keep = allowed;
        }
        const float* src = samples + (size_t)skip * CHANNELS;
        ring_push_wait(src, keep, tl_frame);
    }
};

// ---------------------------------------------------------------------------
// Reproductor
// ---------------------------------------------------------------------------
} // namespace

struct NakoPlayer {
    ma_device device{};
    bool device_inited = false;
    std::atomic<bool> device_running{false};

    std::vector<std::unique_ptr<Source>> sources;
    mutable std::mutex sources_mtx;

    std::atomic<int32_t> state{NAKO_STATE_STOPPED};
    std::atomic<int64_t> position_frames{0};
    std::atomic<int64_t> duration_frames{0};

    std::atomic<float>   global_gain{1.0f};
    std::atomic<int32_t> global_muted{0};

    std::mutex error_mtx;
    std::deque<ErrorItem> errors;

    void push_error(int32_t idx, int32_t code, const std::string& msg) {
        std::lock_guard<std::mutex> lk(error_mtx);
        if (errors.size() < 256) errors.push_back({idx, code, msg});
    }

    void recompute_duration() {
        int64_t max_end = 0;
        for (auto& sp : sources) {
            Source* s = sp.get();
            if (!s->opened.load(std::memory_order_acquire)) continue;
            int64_t end = s->tl_end_frame;
            if (end <= 0) {
                int64_t md = s->media_duration_frame.load(std::memory_order_acquire);
                if (md > 0) {
                    int64_t eff = (s->media_out_frame > 0 && s->media_out_frame < md) ? s->media_out_frame : md;
                    end = s->tl_start_frame + std::max<int64_t>(0, eff - s->media_in_frame);
                }
            }
            if (end > max_end) max_end = end;
        }
        duration_frames.store(max_end, std::memory_order_release);
    }
};

namespace {

void player_push_error(NakoPlayer* p, int32_t idx, int32_t code, const std::string& msg) {
    if (p) p->push_error(idx, code, msg);
}

void player_recompute_duration(NakoPlayer* p) {
    if (p) p->recompute_duration();
}

// Callback: sin allocs, sin I/O, sin locks. Unico escritor de read_frame.
static void data_callback(ma_device* dev, void* out, const void* /*in*/, ma_uint32 frames) {
    auto* p = reinterpret_cast<NakoPlayer*>(dev->pUserData);
    float* dst = reinterpret_cast<float*>(out);
    if (!p) return;
    if (frames > CB_MAX_FRM) frames = CB_MAX_FRM;
    std::memset(dst, 0, (size_t)frames * CHANNELS * sizeof(float));

    int32_t st = p->state.load(std::memory_order_acquire);
    if (st != NAKO_STATE_PLAYING && st != NAKO_STATE_PAUSED) return;

    int64_t pos = p->position_frames.load(std::memory_order_relaxed);
    bool playing = (st == NAKO_STATE_PLAYING);
    float ggain = p->global_gain.load(std::memory_order_relaxed);
    bool gmute = p->global_muted.load(std::memory_order_relaxed) != 0;

    size_t nsrc = p->sources.size();
    for (size_t si = 0; si < nsrc; ++si) {
        Source* s = p->sources[si].get();
        if (!s->opened.load(std::memory_order_acquire)) continue;
        if (s->failed.load(std::memory_order_acquire)) continue;

        // Nueva epoca de seek: resetear read/write al target y publicar ring_epoch.
        uint32_t se = s->seek_epoch.load(std::memory_order_acquire);
        uint32_t re = s->ring_epoch.load(std::memory_order_acquire);
        if (se != re) {
            int64_t tgt = s->seek_target_global.load(std::memory_order_acquire);
            s->read_frame.store(tgt, std::memory_order_release);
            s->write_frame.store(tgt, std::memory_order_release);
            s->ring_epoch.store(se, std::memory_order_release);
            continue;
        }

        int64_t start = s->tl_start_frame;
        int64_t end   = s->tl_end_frame;
        int64_t req_start = pos;
        int64_t req_end   = pos + frames;
        if (req_end <= start) continue;
        if (end > 0 && req_start >= end) continue;

        int64_t from = std::max(req_start, start);
        int64_t to   = req_end;
        if (end > 0) to = std::min(to, end);
        if (to <= from) continue;

        int64_t r = s->read_frame.load(std::memory_order_acquire);
        int64_t w = s->write_frame.load(std::memory_order_acquire);
        if (from < r) from = r;
        if (to > w)   to = w;
        if (to <= from) continue;

        float gain = s->gain.load(std::memory_order_relaxed);
        if (s->muted.load(std::memory_order_relaxed)) gain = 0.0f;
        if (gmute) gain = 0.0f;
        gain *= ggain;

        int64_t cap = s->ring_cap_frames;
        const float* ring = s->ring.data();
        for (int64_t f = from; f < to; ++f) {
            int64_t ir = (f & (cap - 1)) * CHANNELS;
            int64_t io = (f - pos) * CHANNELS;
            dst[io + 0] += ring[ir + 0] * gain;
            dst[io + 1] += ring[ir + 1] * gain;
        }
        if (to > r) s->read_frame.store(to, std::memory_order_release);
    }

    if (playing) {
        pos += frames;
        p->position_frames.store(pos, std::memory_order_release);

        int64_t dur = p->duration_frames.load(std::memory_order_acquire);
        if (dur > 0 && pos >= dur) {
            // Fin real: ninguna fuente abierta con datos pendientes ni no-EOF.
            bool all_done = true;
            for (size_t si = 0; si < nsrc; ++si) {
                Source* s = p->sources[si].get();
                if (s->failed.load(std::memory_order_acquire)) continue;
                if (!s->opened.load(std::memory_order_acquire)) { all_done = false; break; }
                if (!s->eof.load(std::memory_order_acquire)) { all_done = false; break; }
                int64_t w = s->write_frame.load(std::memory_order_acquire);
                int64_t r = s->read_frame.load(std::memory_order_acquire);
                if (w > r) { all_done = false; break; }
            }
            if (all_done) p->state.store(NAKO_STATE_ENDED, std::memory_order_release);
        }
    }
}

static void stop_device_sync(NakoPlayer* p) {
    if (!p || !p->device_inited) return;
    if (p->device_running.exchange(false, std::memory_order_acq_rel)) {
        ma_device_stop(&p->device);
    }
}

static void start_device_if_needed(NakoPlayer* p) {
    if (!p || !p->device_inited) return;
    if (!p->device_running.exchange(true, std::memory_order_acq_rel)) {
        ma_device_start(&p->device);
    }
}

} // namespace

// ---------------------------------------------------------------------------
// API C
// ---------------------------------------------------------------------------
extern "C" {

NakoPlayer* nako_player_create(void) {
    auto* p = new NakoPlayer();
    ma_device_config cfg = ma_device_config_init(ma_device_type_playback);
    cfg.playback.format   = ma_format_f32;
    cfg.playback.channels = CHANNELS;
    cfg.sampleRate        = SR;
    cfg.dataCallback      = data_callback;
    cfg.pUserData         = p;
    if (ma_device_init(nullptr, &cfg, &p->device) != MA_SUCCESS) {
        delete p;
        return nullptr;
    }
    p->device_inited = true;
    p->device_running.store(true, std::memory_order_release);
    ma_device_start(&p->device);
    p->state.store(NAKO_STATE_STOPPED, std::memory_order_release);
    return p;
}

void nako_player_destroy(NakoPlayer* p) {
    if (!p) return;
    p->state.store(NAKO_STATE_STOPPED, std::memory_order_release);
    stop_device_sync(p);
    {
        std::lock_guard<std::mutex> lk(p->sources_mtx);
        for (auto& sp : p->sources) sp->stop_worker();
        p->sources.clear();
    }
    if (p->device_inited) {
        ma_device_uninit(&p->device);
        p->device_inited = false;
    }
    delete p;
}

int nako_player_set_timeline(NakoPlayer* p, const NakoSource* sources, int32_t count) {
    if (!p || count < 0 || (count > 0 && !sources)) return NAKO_ERR_INVALID_ARG;

    int32_t prev_state = p->state.load(std::memory_order_acquire);
    stop_device_sync(p);

    std::vector<std::unique_ptr<Source>> new_srcs;
    {
        std::lock_guard<std::mutex> lk(p->sources_mtx);
        for (auto& sp : p->sources) sp->stop_worker();
        p->sources.clear();
    }
    p->position_frames.store(0, std::memory_order_release);
    p->duration_frames.store(0, std::memory_order_release);

    for (int32_t i = 0; i < count; ++i) {
        const NakoSource& d = sources[i];
        if (!d.path) continue;
        auto s = std::make_unique<Source>();
        s->owner = p;
        s->index = i;
        s->path  = d.path;
        s->desc  = d;
        s->tl_start_frame  = us_to_frames(d.timeline_start_us);
        s->media_in_frame  = us_to_frames(d.source_in_us > 0 ? d.source_in_us : 0);
        s->media_out_frame = d.source_out_us > 0 ? us_to_frames(d.source_out_us) : 0;
        s->gain.store(d.volume, std::memory_order_relaxed);
        s->muted.store(d.muted, std::memory_order_relaxed);

        int64_t cap = 1;
        while (cap < (int64_t)SR * RING_SECS) cap <<= 1;
        s->ring_cap_frames = cap;
        s->ring.assign((size_t)cap * CHANNELS, 0.0f);

        s->worker = std::thread([src = s.get()]() { src->worker_main(); });
        new_srcs.push_back(std::move(s));
    }

    {
        std::lock_guard<std::mutex> lk(p->sources_mtx);
        p->sources = std::move(new_srcs);
    }

    // Conservar estado previo. Si estaba PLAYING o PAUSED, reanudar dispositivo.
    if (prev_state == NAKO_STATE_PLAYING || prev_state == NAKO_STATE_PAUSED) {
        p->state.store(NAKO_STATE_STOPPED, std::memory_order_release);
        start_device_if_needed(p);
        p->state.store(NAKO_STATE_PLAYING, std::memory_order_release);
    } else {
        p->state.store(NAKO_STATE_STOPPED, std::memory_order_release);
    }
    return NAKO_OK;
}

int nako_player_play(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    p->position_frames.store(0, std::memory_order_release);
    p->state.store(NAKO_STATE_PLAYING, std::memory_order_release);
    start_device_if_needed(p);
    return NAKO_OK;
}

int nako_player_pause(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    if (p->state.load(std::memory_order_acquire) == NAKO_STATE_PLAYING)
        p->state.store(NAKO_STATE_PAUSED, std::memory_order_release);
    return NAKO_OK;
}

int nako_player_resume(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    if (p->state.load(std::memory_order_acquire) == NAKO_STATE_PAUSED)
        p->state.store(NAKO_STATE_PLAYING, std::memory_order_release);
    return NAKO_OK;
}

int nako_player_stop(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    p->state.store(NAKO_STATE_STOPPED, std::memory_order_release);
    p->position_frames.store(0, std::memory_order_release);
    return NAKO_OK;
}

int nako_player_seek(NakoPlayer* p, int64_t position_us) {
    if (!p || position_us < 0) return NAKO_ERR_INVALID_ARG;
    int64_t tgt = us_to_frames(position_us);
    std::lock_guard<std::mutex> lk(p->sources_mtx);
    for (auto& sp : p->sources) {
        Source* s = sp.get();
        if (s->failed.load(std::memory_order_acquire)) continue;
        // Aceptar aunque opened==false: el worker aplicara el seek tras abrir.
        s->seek_target_global.store(tgt, std::memory_order_release);
        s->seek_epoch.fetch_add(1, std::memory_order_acq_rel);
        if (s->opened.load(std::memory_order_acquire)) {
            // El callback detectara el cambio de epoch y reseteara read/write.
        }
    }
    p->position_frames.store(tgt, std::memory_order_release);
    return NAKO_OK;
}

int nako_player_set_volume(NakoPlayer* p, float volume) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    if (volume < 0.0f) volume = 0.0f;
    p->global_gain.store(volume, std::memory_order_relaxed);
    return NAKO_OK;
}

int nako_player_set_muted(NakoPlayer* p, int32_t muted) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    p->global_muted.store(muted ? 1 : 0, std::memory_order_relaxed);
    return NAKO_OK;
}

int64_t nako_player_get_position_us(NakoPlayer* p) {
    if (!p) return -1;
    return frames_to_us(p->position_frames.load(std::memory_order_acquire));
}

int32_t nako_player_get_state(NakoPlayer* p) {
    if (!p) return NAKO_ERR_INVALID_ARG;
    return p->state.load(std::memory_order_acquire);
}

int64_t nako_player_get_duration_us(NakoPlayer* p) {
    if (!p) return -1;
    return frames_to_us(p->duration_frames.load(std::memory_order_acquire));
}

int nako_player_pop_error(NakoPlayer* p, int32_t* source_index, int32_t* error_code,
                          char* message, int32_t message_capacity) {
    if (!p || !source_index || !error_code) return NAKO_ERR_INVALID_ARG;
    std::lock_guard<std::mutex> lk(p->error_mtx);
    if (p->errors.empty()) return NAKO_ERR_NOT_FOUND;
    ErrorItem e = std::move(p->errors.front());
    p->errors.pop_front();
    *source_index = e.source_index;
    *error_code   = e.code;
    if (message && message_capacity > 0) {
        int32_t n = (int32_t)e.message.size();
        if (n >= message_capacity) n = message_capacity - 1;
        std::memcpy(message, e.message.data(), (size_t)n);
        message[n] = '\0';
    }
    return NAKO_OK;
}

void nako_player_clear_errors(NakoPlayer* p) {
    if (!p) return;
    std::lock_guard<std::mutex> lk(p->error_mtx);
    p->errors.clear();
}

} // extern "C"
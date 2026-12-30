// Nako Engine - vídeo: un hilo por clip decodifica, escala a RGBA y encola.
#include "internal.h"

extern "C" {
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libavutil/cpu.h>
#include <libavutil/display.h>
#include <libavutil/pixdesc.h>
#include <libswscale/swscale.h>
}

#include <cmath>
#include <cstring>

namespace nako {

int rotation_of(const AVStream* st) {
    const AVPacketSideData* sd = av_packet_side_data_get(
        st->codecpar->coded_side_data, st->codecpar->nb_coded_side_data, AV_PKT_DATA_DISPLAYMATRIX);
    if (!sd) return 0;
    const double a = av_display_rotation_get(reinterpret_cast<const int32_t*>(sd->data));
    if (std::isnan(a)) return 0;
    const int cw = ((int)std::lround(-a / 90.0) * 90) % 360;
    return cw < 0 ? cw + 360 : cw;
}

namespace {

constexpr size_t  QUEUE_MAX = 4;
constexpr int64_t PREROLL   = 2 * SR;   // se decodifica desde 2 s antes del clip
// Cada hilo de FFmpeg retiene un fotograma completo: en 4K son ~12 MB por hilo.
constexpr int     MAX_DECODE_THREADS = 4;

std::atomic<uint64_t> g_serial{1};

class Video final : public VideoSource {
public:
    std::string path;
    int64_t media_in = 0;
    int64_t media_out = 0;
    const std::atomic<int64_t>* position = nullptr;
    ErrorQueue* errors = nullptr;

    void start(int width, int height) {
        out_w = width;
        out_h = height;
        worker = std::thread([this] {
            try { run(); }
            catch (...) { fail(NAKO_ERR_DECODE_FAILED, "excepción al decodificar vídeo"); }
        });
    }

    ~Video() override {
        stop.store(true);
        if (worker.joinable()) worker.join();
        release();
    }

    void seek(int64_t tl_frame) override {
        std::lock_guard<std::mutex> lk(m);
        queue.clear();
        seek_to = tl_frame;
        ++generation;
    }

    void resize(int width, int height) override {
        std::lock_guard<std::mutex> lk(m);
        out_w = width;
        out_h = height;
    }

    std::shared_ptr<const Picture> picture(int64_t pos) override {
        std::lock_guard<std::mutex> lk(m);
        trim(pos);
        if (queue.empty() || queue.front()->time > pos + SR / 10) return nullptr;
        return queue.front();
    }

private:
    std::mutex m;                                   // queue, generation, seek_to, out_w/h
    std::deque<std::shared_ptr<const Picture>> queue;
    uint32_t generation = 1;
    int64_t  seek_to = 0;
    int      out_w = 0, out_h = 0;

    std::atomic<bool> stop{false};
    std::thread worker;

    // Solo worker.
    AVFormatContext* fmt = nullptr;
    AVCodecContext*  dec = nullptr;
    SwsContext*      sws = nullptr;
    AVPacket*        pkt = nullptr;
    AVFrame*         frm = nullptr;
    AVFrame*         held = nullptr;    // último fotograma no posterior a lo pedido
    int      stream = -1;
    int      rotation = 0;
    bool     still = false;
    bool     done = false;
    bool     has_held = false;
    uint32_t gen = 0;
    int64_t  want = 0;                  // tiempo de medio pedido por el último seek
    int64_t  held_time = 0;
    int64_t  last_time = -1;
    std::chrono::steady_clock::time_point published = std::chrono::steady_clock::now();

    static int interrupt(void* self) { return static_cast<Video*>(self)->stop.load() ? 1 : 0; }

    void fail(int code, const std::string& msg) {
        if (!stop.load()) errors->push(index, code, msg);
        failed.store(true);
    }

    void trim(int64_t pos) {
        while (queue.size() >= 2 && queue[1]->time <= pos) queue.pop_front();
    }

    bool stale() {
        std::lock_guard<std::mutex> lk(m);
        return generation != gen;
    }

    // Libera decodificador y demuxer; open() los vuelve a crear.
    void release() {
        sws_freeContext(sws);
        sws = nullptr;
        av_frame_free(&frm);
        av_frame_free(&held);
        av_packet_free(&pkt);
        avcodec_free_context(&dec);
        avformat_close_input(&fmt);
        has_held = false;
        done = false;
        last_time = -1;
    }

    bool open() {
        fmt = avformat_alloc_context();
        if (!fmt) return false;
        fmt->interrupt_callback = {&Video::interrupt, this};
        if (avformat_open_input(&fmt, path.c_str(), nullptr, nullptr) < 0) return false;
        if (avformat_find_stream_info(fmt, nullptr) < 0) return false;

        const AVCodec* codec = nullptr;
        stream = av_find_best_stream(fmt, AVMEDIA_TYPE_VIDEO, -1, -1, &codec, 0);
        if (stream < 0 || !codec) return false;
        AVStream* st = fmt->streams[stream];
        dec = avcodec_alloc_context3(codec);
        if (!dec || avcodec_parameters_to_context(dec, st->codecpar) < 0) return false;
        dec->pkt_timebase = st->time_base;
        dec->thread_count = std::min(MAX_DECODE_THREADS, av_cpu_count());
        if (avcodec_open2(dec, codec, nullptr) < 0) return false;

        rotation = rotation_of(st);
        const std::string name = fmt->iformat->name;
        still = name == "image2" || (name.size() > 5 && name.compare(name.size() - 5, 5, "_pipe") == 0);

        pkt = av_packet_alloc();
        frm = av_frame_alloc();
        held = av_frame_alloc();
        return pkt && frm && held;
    }

    void set_end(int64_t media_end) {
        tl_end.store(tl_start + std::max<int64_t>(0, media_end - media_in));
        end_known.store(true);
    }

    // Escala f a RGBA ajustado al lienzo (respeta SAR y rotación) y lo encola.
    void publish(const AVFrame* f, int64_t media_time) {
        int ow, oh;
        {
            std::lock_guard<std::mutex> lk(m);
            ow = out_w;
            oh = out_h;
        }
        double sar = f->sample_aspect_ratio.num > 0 ? av_q2d(f->sample_aspect_ratio) : 1.0;
        double dw = f->width * sar, dh = f->height;
        const bool turned = rotation == 90 || rotation == 270;
        if (turned) std::swap(dw, dh);
        const double k = std::min(ow / dw, oh / dh);
        const int tw = std::clamp((int)std::lround(dw * k), 1, ow);
        const int th = std::clamp((int)std::lround(dh * k), 1, oh);
        const int sw = turned ? th : tw, sh = turned ? tw : th;

        sws = sws_getCachedContext(sws, f->width, f->height, (AVPixelFormat)f->format,
                                   sw, sh, AV_PIX_FMT_RGBA, SWS_BILINEAR, nullptr, nullptr, nullptr);
        if (!sws) { fail(NAKO_ERR_DECODE_FAILED, "formato de píxel no soportado"); return; }
        const AVPixFmtDescriptor* desc = av_pix_fmt_desc_get((AVPixelFormat)f->format);
        if (desc && !(desc->flags & AV_PIX_FMT_FLAG_RGB)) {
            const bool hd = f->colorspace == AVCOL_SPC_BT709 ||
                            (f->colorspace == AVCOL_SPC_UNSPECIFIED && f->height >= 720);
            sws_setColorspaceDetails(sws, sws_getCoefficients(hd ? SWS_CS_ITU709 : SWS_CS_ITU601),
                                     f->color_range == AVCOL_RANGE_JPEG,
                                     sws_getCoefficients(SWS_CS_DEFAULT), 1, 0, 1 << 16, 1 << 16);
        }

        // Margen: swscale puede escribir algunos bytes más allá de cada fila.
        const int stride = (sw * 4 + 63) & ~63;
        std::unique_ptr<uint8_t[]> scaled(new uint8_t[(size_t)stride * sh + 64]);
        uint8_t* planes[4] = { scaled.get(), nullptr, nullptr, nullptr };
        int strides[4] = { stride, 0, 0, 0 };
        sws_scale(sws, f->data, f->linesize, 0, f->height, planes, strides);

        auto pic = std::make_shared<Picture>();
        pic->width = tw;
        pic->height = th;
        pic->opaque = !desc || !(desc->flags & (AV_PIX_FMT_FLAG_ALPHA | AV_PIX_FMT_FLAG_PAL));
        pic->time = tl_start + std::max<int64_t>(0, media_time - media_in);
        pic->serial = g_serial.fetch_add(1);
        pic->pixels.reset(new uint8_t[(size_t)tw * th * 4]);
        for (int y = 0; y < th; ++y) {
            uint8_t* dst = pic->pixels.get() + (size_t)y * tw * 4;
            if (rotation == 0) {
                std::memcpy(dst, scaled.get() + (size_t)y * stride, (size_t)tw * 4);
                continue;
            }
            for (int x = 0; x < tw; ++x) {
                const int sx = rotation == 90 ? y : rotation == 270 ? sw - 1 - y : sw - 1 - x;
                const int sy = rotation == 90 ? sh - 1 - x : rotation == 270 ? x : sh - 1 - y;
                std::memcpy(dst + (size_t)x * 4, scaled.get() + (size_t)sy * stride + (size_t)sx * 4, 4);
            }
        }

        std::lock_guard<std::mutex> lk(m);
        if (generation != gen) return;
        queue.push_back(std::move(pic));
        published = std::chrono::steady_clock::now();
    }

    void flush_held() {
        if (!has_held) return;
        publish(held, held_time);
        if (!still) { av_frame_unref(held); has_held = false; }
    }

    // Los fotogramas atrasados se descartan sin escalarlos.
    void handle() {
        const AVStream* st = fmt->streams[stream];
        int64_t t = last_time < 0 ? media_in : last_time + SR / 30;
        if (frm->best_effort_timestamp != AV_NOPTS_VALUE) {
            double secs = (double)frm->best_effort_timestamp * av_q2d(st->time_base);
            if (fmt->start_time != AV_NOPTS_VALUE) secs -= (double)fmt->start_time / AV_TIME_BASE;
            t = (int64_t)(secs * SR + 0.5);
        }
        last_time = t;
        if (still) t = media_in;
        else if (media_out > 0 && t >= media_out) {
            flush_held();
            done = true;
            av_frame_unref(frm);
            return;
        }

        const int64_t now = std::max(want, media_in + std::max<int64_t>(0, position->load() - tl_start));
        const bool starving = std::chrono::steady_clock::now() - published > std::chrono::milliseconds(150);
        if (still || (t <= now && !starving)) {
            av_frame_unref(held);
            av_frame_move_ref(held, frm);
            held_time = t;
            has_held = true;
            return;
        }
        if (t > now) flush_held();
        publish(frm, t);
        av_frame_unref(frm);
        av_frame_unref(held);
        has_held = false;
    }

    void receive() {
        while (!stop.load() && !done && !stale()) {
            const int r = avcodec_receive_frame(dec, frm);
            if (r < 0) {
                if (r != AVERROR(EAGAIN) && r != AVERROR_EOF)
                    errors->push(index, NAKO_ERR_DECODE_FAILED, "fallo al decodificar vídeo");
                return;
            }
            handle();
        }
    }

    void do_seek(int64_t tl_frame) {
        want = media_in + std::max<int64_t>(0, tl_frame - tl_start);
        published = std::chrono::steady_clock::now();
        if (still && has_held) { publish(held, media_in); return; }

        const bool first = last_time < 0 && !done;
        done = false;
        last_time = -1;
        has_held = false;
        av_frame_unref(held);
        if (still || (first && want == 0)) return;

        const AVRational tb = fmt->streams[stream]->time_base;
        int64_t ts = (int64_t)((double)want / SR / av_q2d(tb));
        if (fmt->start_time != AV_NOPTS_VALUE) ts += av_rescale_q(fmt->start_time, AV_TIME_BASE_Q, tb);
        if (av_seek_frame(fmt, stream, ts, AVSEEK_FLAG_BACKWARD) < 0 &&
            av_seek_frame(fmt, stream, 0, AVSEEK_FLAG_BACKWARD) < 0) {
            errors->push(index, NAKO_ERR_DECODE_FAILED, "seek de vídeo fallido");
            done = true;
            return;
        }
        avcodec_flush_buffers(dec);
    }

    // Duración del stream abierto; solo importa si el clip no trae un fin.
    void learn_end() {
        const AVStream* st = fmt->streams[stream];
        int64_t dur = 0;
        if (st->duration > 0 && st->duration != AV_NOPTS_VALUE)
            dur = (int64_t)((double)st->duration * av_q2d(st->time_base) * SR + 0.5);
        else if (fmt->duration > 0 && fmt->duration != AV_NOPTS_VALUE)
            dur = (int64_t)((double)fmt->duration / AV_TIME_BASE * SR + 0.5);
        if (dur > 0) set_end(dur);
    }

    // Solo se mantienen abiertos los clips cercanos al cabezal.
    bool needed(int64_t pos) const {
        if (pos + PREROLL < tl_start) return false;
        return !end_known.load() || pos < tl_end.load() + SR;
    }

    void run() {
        if (media_out > 0) set_end(media_out);

        int seen_w = 0, seen_h = 0;
        while (!stop.load()) {
            const int64_t pos = position->load();
            if (!needed(pos)) {
                if (fmt) {
                    release();
                    std::lock_guard<std::mutex> lk(m);
                    queue.clear();
                }
                nap(10);
                continue;
            }
            if (!fmt) {
                if (!open()) { fail(NAKO_ERR_OPEN_FAILED, "no se pudo abrir el vídeo"); return; }
                if (!end_known.load()) learn_end();
                std::lock_guard<std::mutex> lk(m);
                seek_to = position->load();
                ++generation;
                continue;
            }
            int64_t target = 0;
            bool moved = false, resized = false, full = false;
            {
                std::lock_guard<std::mutex> lk(m);
                resized = seen_w && (seen_w != out_w || seen_h != out_h);
                seen_w = out_w;
                seen_h = out_h;
                if (resized) { queue.clear(); seek_to = pos; ++generation; }
                if (generation != gen) { gen = generation; target = seek_to; moved = true; }
                else {
                    trim(pos);
                    full = queue.size() >= QUEUE_MAX;
                    if (end_known.load() && pos > tl_end.load() + SR) queue.clear();
                }
            }
            if (moved) { do_seek(target); continue; }
            const bool far = pos + PREROLL < tl_start || (end_known.load() && pos >= tl_end.load());
            if (done || full || far) { nap(5); continue; }

            const int r = av_read_frame(fmt, pkt);
            if (r == AVERROR(EAGAIN)) { nap(2); continue; }
            if (r < 0) {
                if (r != AVERROR_EOF && !stop.load())
                    errors->push(index, NAKO_ERR_DECODE_FAILED, "fallo de lectura de vídeo");
                avcodec_send_packet(dec, nullptr);
                receive();
                if (stale()) continue;
                flush_held();
                if (!end_known.load() && last_time >= 0) set_end(last_time);
                end_known.store(true);
                done = true;
                continue;
            }
            if (pkt->stream_index == stream && avcodec_send_packet(dec, pkt) >= 0) receive();
            av_packet_unref(pkt);
        }
    }
};

} // namespace

std::unique_ptr<VideoSource> make_video_source(
    const NakoClip& c, int32_t index, int width, int height,
    const std::atomic<int64_t>* position, ErrorQueue* errors)
{
    auto v = std::make_unique<Video>();
    v->index     = index;
    v->track     = c.track;
    v->opacity   = std::clamp(c.opacity, 0.0f, 1.0f);
    v->path      = c.path;
    v->tl_start  = us_to_frames(std::max<int64_t>(0, c.timeline_start_us));
    v->media_in  = us_to_frames(std::max<int64_t>(0, c.source_in_us));
    v->media_out = c.source_out_us > 0 ? us_to_frames(c.source_out_us) : 0;
    v->position  = position;
    v->errors    = errors;
    v->seek(position->load());
    v->start(width, height);
    return v;
}

} // namespace nako

extern "C" int nako_probe(const char* path, NakoMediaInfo* info) {
    if (!path || !info) return NAKO_ERR_INVALID_ARG;
    *info = NakoMediaInfo{};
    AVFormatContext* fmt = nullptr;
    if (avformat_open_input(&fmt, path, nullptr, nullptr) < 0) return NAKO_ERR_OPEN_FAILED;
    if (avformat_find_stream_info(fmt, nullptr) < 0) {
        avformat_close_input(&fmt);
        return NAKO_ERR_OPEN_FAILED;
    }
    if (fmt->duration > 0 && fmt->duration != AV_NOPTS_VALUE)
        info->duration_us = av_rescale_q(fmt->duration, AV_TIME_BASE_Q, AVRational{1, 1000000});
    const int v = av_find_best_stream(fmt, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
    if (v >= 0 && !(fmt->streams[v]->disposition & AV_DISPOSITION_ATTACHED_PIC)) {
        AVStream* st = fmt->streams[v];
        info->has_video = 1;
        info->width = st->codecpar->width;
        info->height = st->codecpar->height;
        const int rot = nako::rotation_of(st);
        if (rot == 90 || rot == 270) std::swap(info->width, info->height);
        const AVRational r = av_guess_frame_rate(fmt, st, nullptr);
        if (r.num > 0 && r.den > 0) info->fps = av_q2d(r);
    }
    const int a = av_find_best_stream(fmt, AVMEDIA_TYPE_AUDIO, -1, -1, nullptr, 0);
    if (a >= 0) {
        info->has_audio = 1;
        info->sample_rate = fmt->streams[a]->codecpar->sample_rate;
        info->channels = fmt->streams[a]->codecpar->ch_layout.nb_channels;
    }
    avformat_close_input(&fmt);
    return NAKO_OK;
}

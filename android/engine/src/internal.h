// Nako Engine - utilidades internas compartidas por audio y vídeo.
#pragma once
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

#include "nako.h"

namespace nako {

constexpr int     SR       = 48000;   // unidad de tiempo interna: frames de audio
constexpr int64_t US_PER_S = 1000000;

inline int64_t us_to_frames(int64_t us) { return us / US_PER_S * SR + us % US_PER_S * SR / US_PER_S; }
inline int64_t frames_to_us(int64_t f)  { return f / SR * US_PER_S + f % SR * US_PER_S / SR; }
inline void nap(int ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }

struct ErrorItem {
    int32_t source_index;
    int32_t code;
    std::string message;
};

struct ErrorQueue {
    std::mutex m;
    std::deque<ErrorItem> items;

    void push(int32_t idx, int32_t code, const std::string& msg) {
        std::lock_guard<std::mutex> lk(m);
        if (items.size() < 256) items.push_back({idx, code, msg});
    }
};

// Imagen RGBA ya escalada y orientada.
struct Picture {
    int64_t  time = 0;       // frame de timeline
    uint64_t serial = 0;
    int      width = 0;
    int      height = 0;
    bool     opaque = true;
    std::unique_ptr<uint8_t[]> pixels;
};

struct VideoSource {
    virtual ~VideoSource() = default;
    virtual void seek(int64_t tl_frame) = 0;
    virtual void resize(int width, int height) = 0;
    // Imagen vigente en pos; nullptr si aún no está decodificada.
    virtual std::shared_ptr<const Picture> picture(int64_t pos) = 0;

    int32_t index = 0;
    int32_t track = 0;
    int64_t tl_start = 0;
    float   opacity = 1.0f;
    std::atomic<int64_t> tl_end{0};
    std::atomic<bool>    end_known{false};
    std::atomic<bool>    failed{false};
};

// position debe sobrevivir a la fuente.
std::unique_ptr<VideoSource> make_video_source(
    const NakoClip& clip, int32_t index, int width, int height,
    const std::atomic<int64_t>* position, ErrorQueue* errors);

} // namespace nako

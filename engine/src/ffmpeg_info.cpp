#include <cstdint>
#include "engine.h"
extern "C" {
#include <libavutil/avutil.h>
}

extern "C" __declspec(dllexport) const char* engine_ffmpeg_version() {
    return av_version_info();
}

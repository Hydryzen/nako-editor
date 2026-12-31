#include <cstdint>
#include "export.h"
#include "engine.h"
extern "C" {
#include <libavutil/avutil.h>
}

extern "C" NAKO_API const char* engine_ffmpeg_version() {
    return av_version_info();
}

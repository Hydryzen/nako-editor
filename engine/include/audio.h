#ifndef NAKO_AUDIO_H
#define NAKO_AUDIO_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdint.h>

/* Opaque player handle. */
typedef struct NakoPlayer NakoPlayer;

/* Source description passed from Python (unified for AudioClip and Clip audio). */
typedef struct NakoSource
{
    const char* path;          /* UTF-8 file path */
    int64_t timeline_start_us; /* start position on the timeline, microseconds */
    int64_t source_in_us;      /* in-point inside the media, microseconds */
    int64_t source_out_us;     /* out-point inside the media, microseconds; <=0 means "to end" */
    float   volume;            /* linear gain, 1.0 = unity */
    int32_t muted;             /* 0/1 */
} NakoSource;

/* Player state returned by nako_player_get_state. */
enum NakoState
{
    NAKO_STATE_STOPPED = 0,
    NAKO_STATE_PLAYING = 1,
    NAKO_STATE_PAUSED  = 2,
    NAKO_STATE_ENDED   = 3
};

/* Error codes (negative values are errors). */
enum NakoError
{
    NAKO_OK                = 0,
    NAKO_ERR_INVALID_ARG   = -1,
    NAKO_ERR_DEVICE        = -2,
    NAKO_ERR_OPEN_FAILED   = -3,
    NAKO_ERR_DECODE_FAILED = -4,
    NAKO_ERR_BUSY          = -5,
    NAKO_ERR_NOT_FOUND     = -6
};

/* Lifecycle. */
__declspec(dllexport) NakoPlayer* nako_player_create(void);
__declspec(dllexport) void        nako_player_destroy(NakoPlayer* p);

/* Timeline. Asynchronous: copies sources, returns immediately.
   The worker opens decoders and reports per-source errors via
   nako_player_pop_error. Replaces any previous timeline;
   keeps position and transport state. */
__declspec(dllexport) int nako_player_set_timeline(
    NakoPlayer* p,
    const NakoSource* sources,
    int32_t count);

/* Per-source gain/mute, live. source_index = position in the set_timeline array. */
__declspec(dllexport) int nako_player_set_source_gain(
    NakoPlayer* p, int32_t source_index, float volume, int32_t muted);

/* Minimum timeline duration (e.g. video longer than audio). Playback continues
   in silence until max(this, last audio clip end). 0 disables. */
__declspec(dllexport) int nako_player_set_min_duration_us(
    NakoPlayer* p, int64_t duration_us);

/* Transport. play() starts at the current position (from 0 after ENDED);
   stop() rewinds to 0. */
__declspec(dllexport) int nako_player_play(NakoPlayer* p);
__declspec(dllexport) int nako_player_pause(NakoPlayer* p);
__declspec(dllexport) int nako_player_resume(NakoPlayer* p);
__declspec(dllexport) int nako_player_stop(NakoPlayer* p);

/* Seek. Asynchronous. Position in microseconds from timeline start. */
__declspec(dllexport) int nako_player_seek(NakoPlayer* p, int64_t position_us);

/* Global gain and mute (linear). */
__declspec(dllexport) int nako_player_set_volume(NakoPlayer* p, float volume);
__declspec(dllexport) int nako_player_set_muted(NakoPlayer* p, int32_t muted);

/* Queries. */
__declspec(dllexport) int64_t nako_player_get_position_us(NakoPlayer* p);
__declspec(dllexport) int32_t nako_player_get_state(NakoPlayer* p);
__declspec(dllexport) int64_t nako_player_get_duration_us(NakoPlayer* p);

/* Error queue: returns NAKO_OK and fills buffers if an error is available.
   source_index is -1 for global errors. */
__declspec(dllexport) int nako_player_pop_error(
    NakoPlayer* p,
    int32_t* source_index,
    int32_t* error_code,
    char* message,
    int32_t message_capacity);

/* Clear all queued errors. */
__declspec(dllexport) void nako_player_clear_errors(NakoPlayer* p);

#ifdef __cplusplus
}
#endif

#endif

/* Nako Engine - API pública (timeline de audio y vídeo). */
#ifndef NAKO_H
#define NAKO_H

#include "audio.h"

#ifdef __cplusplus
extern "C" {
#endif

enum NakoClipFlags
{
    NAKO_CLIP_AUDIO = 1,
    NAKO_CLIP_VIDEO = 2   /* vídeo o imagen fija */
};

typedef struct NakoClip
{
    const char* path;          /* UTF-8 */
    int64_t timeline_start_us;
    int64_t source_in_us;
    int64_t source_out_us;     /* <=0: hasta el final. Imágenes fijas: obligatorio (duración) */
    int32_t flags;             /* NakoClipFlags */
    int32_t track;             /* vídeo: la pista mayor se dibuja encima */
    float   volume;
    int32_t muted;
    float   opacity;           /* 0..1 */
} NakoClip;

typedef struct NakoVideoInfo
{
    int32_t  width;
    int32_t  height;
    int32_t  stride;
    int32_t  ready;            /* 0: algún clip activo todavía no tiene imagen */
    int64_t  position_us;
    uint64_t serial;           /* entrada: último recibido; salida: el actual */
} NakoVideoInfo;

typedef struct NakoMediaInfo
{
    int64_t duration_us;
    int32_t width;
    int32_t height;
    double  fps;
    int32_t has_video;
    int32_t has_audio;
    int32_t sample_rate;
    int32_t channels;
} NakoMediaInfo;

#define NAKO_VIDEO_UNCHANGED 1

/* Reemplaza todo el timeline; conserva posición y estado. source_index de los
   errores = posición en el array. */
__declspec(dllexport) int nako_player_set_clips(
    NakoPlayer* p, const NakoClip* clips, int32_t count);

/* Tamaño del lienzo (RGBA8888) y color de fondo. Por defecto 1280x720 negro. */
__declspec(dllexport) int nako_player_set_video_output(
    NakoPlayer* p, int32_t width, int32_t height,
    uint8_t r, uint8_t g, uint8_t b);

/* Compone el fotograma de la posición actual en buffer (width*height*4 bytes).
   Devuelve NAKO_OK, NAKO_VIDEO_UNCHANGED (buffer intacto) o un error.
   Con capacidad insuficiente rellena width/height/stride y devuelve INVALID_ARG. */
__declspec(dllexport) int nako_player_get_video_frame(
    NakoPlayer* p, uint8_t* buffer, int64_t capacity, NakoVideoInfo* info);

/* Fotograma sin componer del clip clip_index (índice en set_clips), ajustado
   al lienzo, para clientes que componen por su cuenta. info->width/height son
   los de la capa y el stride es width*4. NOT_FOUND: inactivo o aún sin imagen. */
__declspec(dllexport) int nako_player_get_clip_frame(
    NakoPlayer* p, int32_t clip_index, uint8_t* buffer, int64_t capacity,
    NakoVideoInfo* info);

__declspec(dllexport) int nako_probe(const char* path, NakoMediaInfo* info);

#ifdef __cplusplus
}
#endif

#endif

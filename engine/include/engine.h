#ifndef ENGINE_H
#define ENGINE_H

#include "export.h"
#ifdef __cplusplus
extern "C" {
#endif

typedef struct Frame
{
    unsigned char* pixels;
    int width;
    int height;
    int stride;
} Frame;

typedef struct Image
{
    unsigned char* pixels;
    int width;
    int height;
    int stride;
} Image;

NAKO_API int engine_init(void);
NAKO_API void engine_shutdown(void);
NAKO_API const char* engine_version(void);

NAKO_API Frame* frame_create(int width, int height);
NAKO_API void frame_destroy(Frame* frame);
NAKO_API void frame_fill(
    Frame* frame,
    unsigned char r,
    unsigned char g,
    unsigned char b,
    unsigned char a
);

NAKO_API Image* image_create(int width, int height);
NAKO_API Image* image_load(const char* path);
NAKO_API void image_draw(Frame* frame, Image* image, int x, int y);
NAKO_API void image_draw_scaled(
    Frame* frame,
    Image* image,
    int x,
    int y,
    int width,
    int height
);
NAKO_API void image_destroy(Image* image);

#ifdef __cplusplus
}
#endif

#endif
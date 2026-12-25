#ifndef ENGINE_H
#define ENGINE_H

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

__declspec(dllexport) int engine_init(void);
__declspec(dllexport) void engine_shutdown(void);
__declspec(dllexport) const char* engine_version(void);

__declspec(dllexport) Frame* frame_create(int width, int height);
__declspec(dllexport) void frame_destroy(Frame* frame);
__declspec(dllexport) void frame_fill(
    Frame* frame,
    unsigned char r,
    unsigned char g,
    unsigned char b,
    unsigned char a
);

__declspec(dllexport) Image* image_create(int width, int height);
__declspec(dllexport) Image* image_load(const char* path);
__declspec(dllexport) void image_draw(Frame* frame, Image* image, int x, int y);
__declspec(dllexport) void image_draw_scaled(
    Frame* frame,
    Image* image,
    int x,
    int y,
    int width,
    int height
);
__declspec(dllexport) void image_destroy(Image* image);

#ifdef __cplusplus
}
#endif

#endif
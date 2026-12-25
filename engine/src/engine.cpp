
#include "../include/engine.h"
#include <cstdlib>
#include <cstdint>
#include <limits>
#define STB_IMAGE_IMPLEMENTATION
#include "../libraries/stb_image.h"
#include <cstring>

int engine_init(void)
{
    return 0;
}

void engine_shutdown(void)
{
}

const char* engine_version(void)
{
    return "0.1.0";
}

static unsigned char* allocate_pixels(
    int width,
    int height,
    int* stride)
{
    if (!stride || width <= 0 || height <= 0)
        return nullptr;

    if (width > std::numeric_limits<int>::max() / 4)
        return nullptr;

    size_t row_stride = static_cast<size_t>(width) * 4;

    if (static_cast<size_t>(height) >
        std::numeric_limits<size_t>::max() / row_stride)
        return nullptr;

    unsigned char* pixels = static_cast<unsigned char*>(
        std::calloc(static_cast<size_t>(height), row_stride)
    );

    if (!pixels)
        return nullptr;

    *stride = static_cast<int>(row_stride);

    return pixels;
}


Frame* frame_create(int width, int height)
{
    Frame* frame = static_cast<Frame*>(std::malloc(sizeof(Frame)));

    if (!frame)
        return nullptr;

    frame->pixels = allocate_pixels(
        width,
        height,
        &frame->stride
    );

    if (!frame->pixels)
    {
        std::free(frame);
        return nullptr;
    }

    frame->width = width;
    frame->height = height;

    return frame;
}
void frame_destroy(Frame* frame)
{
    if (!frame)
        return;

    std::free(frame->pixels);
    std::free(frame);
}

void frame_fill(
    Frame* frame,
    unsigned char r,
    unsigned char g,
    unsigned char b,
    unsigned char a)
{
    if (!frame)
        return;

    for (int y = 0; y < frame->height; y++)
    {
        unsigned char* row =
            frame->pixels + static_cast<size_t>(y) * frame->stride;

        for (int x = 0; x < frame->width; x++)
        {
            unsigned char* pixel = row + static_cast<size_t>(x) * 4;

            pixel[0] = r;
            pixel[1] = g;
            pixel[2] = b;
            pixel[3] = a;
        }
    }
}

Image* image_create(int width, int height)
{
    Image* image = static_cast<Image*>(std::malloc(sizeof(Image)));

    if (!image)
        return nullptr;

    image->pixels = allocate_pixels(
        width,
        height,
        &image->stride
    );

    if (!image->pixels)
    {
        std::free(image);
        return nullptr;
    }

    image->width = width;
    image->height = height;

    return image;
}

Image* image_load(const char* path)
{
    if (!path || path[0] == '\0')
        return nullptr;

    int width;
    int height;
    int channels;

    unsigned char* decoded = stbi_load(
        path,
        &width,
        &height,
        &channels,
        STBI_rgb_alpha
    );

    if (!decoded)
        return nullptr;

    Image* image = image_create(width, height);

    if (!image)
    {
        stbi_image_free(decoded);
        return nullptr;
    }

    std::memcpy(
        image->pixels,
        decoded,
        static_cast<size_t>(image->stride) * image->height
    );

    stbi_image_free(decoded);

    return image;
}



void image_draw(
    Frame* frame,
    Image* image,
    int x,
    int y)
{
    if (!frame || !image || !frame->pixels || !image->pixels)
        return;

    for (int iy = 0; iy < image->height; iy++)
    {
        int dy = y + iy;

        if (dy < 0 || dy >= frame->height)
            continue;

        for (int ix = 0; ix < image->width; ix++)
        {
            int dx = x + ix;

            if (dx < 0 || dx >= frame->width)
                continue;

            unsigned char* src =
                image->pixels +
                static_cast<size_t>(iy) * image->stride +
                static_cast<size_t>(ix) * 4;

            unsigned char* dst =
                frame->pixels +
                static_cast<size_t>(dy) * frame->stride +
                static_cast<size_t>(dx) * 4;

            float alpha = src[3] / 255.0f;
            float inverse_alpha = 1.0f - alpha;

            dst[0] = static_cast<unsigned char>(
                src[0] * alpha + dst[0] * inverse_alpha
            );

            dst[1] = static_cast<unsigned char>(
                src[1] * alpha + dst[1] * inverse_alpha
            );

            dst[2] = static_cast<unsigned char>(
                src[2] * alpha + dst[2] * inverse_alpha
            );

            dst[3] = static_cast<unsigned char>(
                src[3] + dst[3] * inverse_alpha
            );
        }
    }
}

void image_draw_scaled(
    Frame* frame,
    Image* image,
    int x,
    int y,
    int width,
    int height)
{
    if (!frame || !image || !frame->pixels || !image->pixels)
        return;

    if (width <= 0 || height <= 0)
        return;

    for (int iy = 0; iy < height; iy++)
    {
        int dy = y + iy;

        if (dy < 0 || dy >= frame->height)
            continue;

        int sy = static_cast<int>(
            static_cast<double>(iy) * image->height / height
        );

        for (int ix = 0; ix < width; ix++)
        {
            int dx = x + ix;

            if (dx < 0 || dx >= frame->width)
                continue;

            int sx = static_cast<int>(
                static_cast<double>(ix) * image->width / width
            );

            unsigned char* src =
                image->pixels +
                static_cast<size_t>(sy) * image->stride +
                static_cast<size_t>(sx) * 4;

            unsigned char* dst =
                frame->pixels +
                static_cast<size_t>(dy) * frame->stride +
                static_cast<size_t>(dx) * 4;

            float alpha = src[3] / 255.0f;
            float inverse_alpha = 1.0f - alpha;

            dst[0] = static_cast<unsigned char>(
                src[0] * alpha + dst[0] * inverse_alpha
            );

            dst[1] = static_cast<unsigned char>(
                src[1] * alpha + dst[1] * inverse_alpha
            );

            dst[2] = static_cast<unsigned char>(
                src[2] * alpha + dst[2] * inverse_alpha
            );

            dst[3] = static_cast<unsigned char>(
                src[3] + dst[3] * inverse_alpha
            );
        }
    }
}


void image_destroy(Image* image)
{
    if (!image)
        return;

    std::free(image->pixels);
    std::free(image);
}
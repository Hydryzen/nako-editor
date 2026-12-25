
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

Frame* frame_create(int width, int height)
{
    if (width <= 0 || height <= 0)
        return nullptr;

    if (width > std::numeric_limits<int>::max() / 4)
        return nullptr;

    size_t stride = static_cast<size_t>(width) * 4;

    if (static_cast<size_t>(height) >
        std::numeric_limits<size_t>::max() / stride)
        return nullptr;

    Frame* frame = static_cast<Frame*>(std::malloc(sizeof(Frame)));

    if (!frame)
        return nullptr;

    frame->pixels = static_cast<unsigned char*>(
        std::calloc(static_cast<size_t>(height), stride)
    );

    if (!frame->pixels)
    {
        std::free(frame);
        return nullptr;
    }

    frame->width = width;
    frame->height = height;
    frame->stride = static_cast<int>(stride);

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
    if (width <= 0 || height <= 0)
        return nullptr;

    if (width > std::numeric_limits<int>::max() / 4)
        return nullptr;

    size_t stride = static_cast<size_t>(width) * 4;

    if (static_cast<size_t>(height) >
        std::numeric_limits<size_t>::max() / stride)
        return nullptr;

    Image* image = static_cast<Image*>(std::malloc(sizeof(Image)));

    if (!image)
        return nullptr;

    image->pixels = static_cast<unsigned char*>(
        std::calloc(static_cast<size_t>(height), stride)
    );

    if (!image->pixels)
    {
        std::free(image);
        return nullptr;
    }

    image->width = width;
    image->height = height;
    image->stride = static_cast<int>(stride);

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

void image_destroy(Image* image)
{
    if (!image)
        return;

    std::free(image->pixels);
    std::free(image);
}
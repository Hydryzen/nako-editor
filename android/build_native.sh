#!/usr/bin/env bash
# Compila FFmpeg (LGPL, compartido) y Nako Engine para Android arm64.
# Uso: android/build_native.sh <ruta NDK> <carpeta con las fuentes de FFmpeg>
set -euo pipefail

NDK="$1"
FFSRC="$(realpath "$2")"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API=28
TC="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"
PREFIX="$ROOT/android/build/ffmpeg"
OUT="$ROOT/android/build/jniLibs"

# OpenH264 (BSD): el codificador H.264 que usa el exportador.
H264="$ROOT/android/build/openh264"
if [ ! -f "$H264/lib/libopenh264.a" ]; then
  git clone -q --depth 1 --branch v2.6.0 https://github.com/cisco/openh264 "$ROOT/android/build/openh264-src"
  make -C "$ROOT/android/build/openh264-src" -j"$(nproc)" OS=android ARCH=arm64 \
    NDKROOT="$NDK" NDKLEVEL=$API TARGET=android-$API PREFIX="$H264" \
    libraries
  make -C "$ROOT/android/build/openh264-src" OS=android ARCH=arm64 \
    NDKROOT="$NDK" NDKLEVEL=$API TARGET=android-$API PREFIX="$H264" install-static
fi

if [ ! -f "$PREFIX/lib/libavcodec_nako.so" ]; then
  (
    cd "$FFSRC"
    PKG_CONFIG_LIBDIR="$H264/lib/pkgconfig" ./configure --prefix="$PREFIX" --target-os=android --arch=aarch64 \
      --cpu=armv8-a --enable-cross-compile \
      --cc="$TC/aarch64-linux-android$API-clang" \
      --cxx="$TC/aarch64-linux-android$API-clang++" \
      --ar="$TC/llvm-ar" --nm="$TC/llvm-nm" \
      --ranlib="$TC/llvm-ranlib" --strip="$TC/llvm-strip" \
      --enable-shared --disable-static --disable-doc --disable-ffplay \
      --disable-avdevice --build-suffix=_nako \
      --enable-libopenh264 --pkg-config=pkg-config --pkg-config-flags=--static \
      --extra-libs="-lc++_static -lc++abi -lm" \
      --extra-ldflags="-Wl,-z,max-page-size=16384"
    make -j"$(nproc)"
    make install
  )
fi

cmake -S "$ROOT/android/engine" -B "$ROOT/android/build/engine" \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-$API \
  -DANDROID_STL=c++_shared -DCMAKE_BUILD_TYPE=Release \
  -DFFMPEG_ROOT="$PREFIX"
cmake --build "$ROOT/android/build/engine" -j"$(nproc)"

mkdir -p "$OUT"
cp "$ROOT/android/engine/out/libengine.so" "$PREFIX"/lib/*_nako.so "$OUT/"
# Los ejecutables viajan como lib*.so: Android solo permite ejecutar desde ahí.
cp "$PREFIX"/bin/ffmpeg* "$OUT/libffmpeg_exec.so"
cp "$PREFIX"/bin/ffprobe* "$OUT/libffprobe_exec.so"
"$TC/llvm-strip" "$OUT"/*.so

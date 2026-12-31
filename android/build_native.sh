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

if [ ! -f "$PREFIX/lib/libavcodec_nako.so" ]; then
  (
    cd "$FFSRC"
    ./configure --prefix="$PREFIX" --target-os=android --arch=aarch64 \
      --cpu=armv8-a --enable-cross-compile \
      --cc="$TC/aarch64-linux-android$API-clang" \
      --cxx="$TC/aarch64-linux-android$API-clang++" \
      --ar="$TC/llvm-ar" --nm="$TC/llvm-nm" \
      --ranlib="$TC/llvm-ranlib" --strip="$TC/llvm-strip" \
      --enable-shared --disable-static --disable-programs --disable-doc \
      --disable-avdevice --disable-avfilter --build-suffix=_nako \
      --extra-ldflags="-Wl,-z,max-page-size=16384"
    make -j"$(nproc)"
    make install
  )
fi

cmake -S "$ROOT/engine" -B "$ROOT/android/build/engine" \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-$API \
  -DANDROID_STL=c++_shared -DCMAKE_BUILD_TYPE=Release \
  -DFFMPEG_ROOT="$PREFIX"
cmake --build "$ROOT/android/build/engine" -j"$(nproc)"

mkdir -p "$OUT"
cp "$ROOT/engine/out/libengine.so" "$PREFIX"/lib/*_nako.so "$OUT/"
"$TC/llvm-strip" "$OUT"/*.so
